import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


class DeploymentTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.root = self.base / "camera"
        self.current = self.root / "current"
        self.app = self.base / "_main/deploy"
        shutil.copytree(Path(__file__).resolve().parent, self.app)
        for relative in (
            "apps/manual_control/oakd_streamer",
            "mechanism/perception/stream/vision_config.json",
            "mechanism/perception/stream/test_vision_pipeline.py",
            "third_party/depthai/lib/libdepthai-core.so",
            "third_party/depthai/lib/libdynamic_calibration.so",
        ):
            path = self.base / "_main" / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("fixture")
            path.chmod(0o755)
        activate = self.app / "activate.sh"
        activate.write_text(
            activate.read_text()
            .replace("/opt/homebot", str(self.root))
            .replace("/etc/systemd/system", str(self.base))
        )
        self.stub(
            "git",
            """
            [[ $1 == -C && $2 == "$RUNFILES_DIR" ]]
            case $3 in
                rev-parse) cat "$2/head" ;;
                status) if [[ -f "$2/dirty" ]]; then echo " M vision_config.json"; fi ;;
                *) exit 1 ;;
            esac
        """,
        )
        (self.base / "head").write_text("a" * 40)
        self.stub(
            "ssh",
            """
            command=${3#sudo -n }
            if [[ $FAULT == truncate ]]; then
                head -c 20 | bash -c "$command"
            else
                bash -c "$command"
            fi
        """,
        )
        self.stub(
            "ldd",
            """
            if [[ $FAULT == dependencies ]]; then echo "libdepthai-core.so => not found"; fi
        """,
        )
        self.stub("flock", "exit 0")
        self.stub("sleep", "exit 0")
        self.stub(
            "mv",
            """
            if [[ $1 == -Tf ]]; then
                /usr/bin/python3 -c 'import os,sys; os.replace(*sys.argv[1:])' "$2" "$3"
            else
                /bin/mv "$@"
            fi
        """,
        )
        self.stub(
            "systemctl",
            """
            echo "$@" >> "$RUNFILES_DIR/log"
            case $1 in
                start) [[ $FAULT != start || -f "$RUNFILES_DIR/camera/current/good" ]] ;;
                show)
                    if [[ $FAULT == restart && -e "$RUNFILES_DIR/seen" ]]; then
                        echo 456
                    else
                        touch "$RUNFILES_DIR/seen"
                        echo 123
                    fi ;;

                is-active)
                    if [[ $FAULT == second && $3 == homebot-extra.service ]]; then
                        exit 1
                    fi
                    [[ $FAULT != unhealthy ]] ;;
            esac
        """,
        )

    def stub(self, name, body):
        script = self.base / name
        script.write_text("#!/bin/bash\nset -eu\n" + body)
        script.chmod(0o755)

    def deploy(self, fault=""):
        result = subprocess.run(
            ["bash", self.app / "deploy.sh", "test@localhost"],
            env=dict(
                os.environ,
                RUNFILES_DIR=str(self.base),
                FAULT=fault,
                BUILD_WORKSPACE_DIRECTORY=str(self.base),
                PATH=f"{self.base}:/usr/bin:/bin:/sbin",
            ),
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode == 0, not fault, result.stderr)

    def test_releases(self):
        self.deploy("start")
        self.assertFalse(self.current.is_symlink())
        self.deploy()
        old = self.current.resolve()
        self.assertIn("-" + "a" * 12 + ".", old.name)
        self.assertIn("version.json", (old / "manifest.sha256").read_text())
        files = {item.name for item in (old / "apps/oakd").iterdir()}
        self.assertEqual(
            files,
            {
                "oakd_streamer",
                "vision_config.json",
                "test_vision_pipeline.py",
                "libdepthai-core.so",
                "libdynamic_calibration.so",
            },
        )
        (self.base / "head").write_text("b" * 40)
        (self.base / "dirty").touch()
        (old / "good").touch()
        log = self.base / "log"
        before = log.read_text()
        self.deploy("truncate")
        self.deploy("dependencies")
        self.assertEqual(log.read_text(), before)
        for fault in ("start", "unhealthy", "restart"):
            (self.base / "seen").unlink(missing_ok=True)
            self.deploy(fault)
            self.assertEqual(self.current.resolve(), old)
            self.assertEqual(
                json.loads((self.current / "version.json").read_text()),
                {"commit": "a" * 40, "dirty": False},
            )
            self.assertTrue(log.read_text().endswith("start homebot.target\n"))
        self.deploy()
        self.assertNotEqual(self.current.resolve(), old)
        self.assertTrue(old.exists())
        self.assertIn("-" + "b" * 12 + "-dirty.", self.current.resolve().name)
        self.assertEqual(
            json.loads((self.current / "version.json").read_text()),
            {"commit": "b" * 40, "dirty": True},
        )

    def test_partial_start_and_membership_change(self):
        self.deploy()
        old = self.current.resolve()
        units = self.app / "systemd"
        target = units / "homebot.target"
        original = target.read_text()
        extra = units / "homebot-extra.service"
        extra.write_text(
            "[Unit]\nPartOf=homebot.target\n[Service]\nExecStart=/bin/sleep infinity\n"
        )
        target.write_text(
            original.replace("[Unit]", "[Unit]\nWants=homebot-extra.service")
        )
        self.deploy("second")
        self.assertEqual(self.current.resolve(), old)
        self.assertEqual((self.base / target.name).read_text(), original)
        self.assertFalse((self.base / extra.name).exists())
        self.assertIn(
            "is-active --quiet homebot-extra.service", (self.base / "log").read_text()
        )
        self.deploy()
        self.assertTrue((self.base / extra.name).exists())
        self.assertIn("enable homebot.target", (self.base / "log").read_text())
        extra.unlink()
        target.write_text(original)
        self.deploy()
        self.assertFalse((self.base / extra.name).exists())
