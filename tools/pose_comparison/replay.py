"""Read oak_live.py binary captures and exercise host-only DepthAI nodes."""

import math
import sys
import time
from datetime import timedelta

import numpy as np


def numbers(fields, count):
    values = list(map(float, fields))
    if len(values) != count or not all(map(math.isfinite, values)):
        raise ValueError("Invalid numeric record")
    return values


def calibration(source):
    cameras = []
    for _ in range(2):
        fx, fy, cx, cy, *matrix = numbers(source.readline(4096).split(), 16)
        transform = np.eye(4)
        transform[:3] = np.reshape(matrix, (3, 4))
        rot = transform[:3, :3]
        if (
            min(fx, fy) <= 0
            or not np.allclose(rot.T @ rot, np.eye(3), atol=1e-4)
            or np.linalg.det(rot) < 0
        ):
            raise ValueError("Invalid camera calibration")
        cameras.append(([[fx, 0, cx], [0, fy, cy], [0, 0, 1]], transform))
    return cameras


def records(source):
    first = None
    imu = frame = -math.inf
    while True:
        line = source.readline(4096)
        if line == b"E\n" and frame > -math.inf and not source.read(1):
            return
        kind, *fields = line.split()
        if kind == b"I":
            t, *sample = numbers(fields, 7)
            if t <= imu:
                raise ValueError("Invalid IMU order")
            if first is None:
                first = t
            imu = t
            yield t, sample, None
        elif kind == b"F":
            (t,) = numbers(fields, 1)
            if first is None or not max(first, frame) < t < imu:
                raise ValueError("Invalid exposure time or IMU coverage")
            frame = t
            pixels = source.read(512000)
            if len(pixels) != 512000:
                raise ValueError("Short stereo pair")
            yield t, None, np.frombuffer(pixels, np.uint8).reshape(2, 400, 640)
        else:
            raise ValueError("Expected I, F or final E")


def basalt(source):
    import depthai as dai

    cameras = calibration(source)
    pipeline = dai.Pipeline(False)
    cal = dai.CalibrationHandler()
    left, right = dai.CameraBoardSocket.CAM_B, dai.CameraBoardSocket.CAM_C
    for socket, (k, _) in zip([left, right], cameras):
        cal.setCameraIntrinsics(socket, k, 640, 400)
    relative = cameras[1][1] @ np.linalg.inv(cameras[0][1])
    cal.setCameraExtrinsics(left, right, relative[:3, :3], relative[:3, 3] * 100)
    pipeline.setCalibrationData(cal)
    node = pipeline.create(dai.node.BasaltVIO)
    node.runSyncOnHost(True)
    transform = dai.TransformData()
    transform.transform.matrix = np.linalg.inv(cameras[0][1]).tolist()
    node.setImuExtrinsics(transform)
    node.setImuUpdateRate(200)
    inputs = [
        port.createInputQueue(64, True) for port in (node.left, node.right, node.imu)
    ]
    output = node.transform.createOutputQueue(128, True)
    pipeline.start()
    print("started", flush=True)
    packets = []
    seq = 0
    for t, sample, pair in records(source):
        if sample:
            packet = dai.IMUPacket()
            for report, xyz in [
                (packet.gyroscope, sample[:3]),
                (packet.acceleroMeter, sample[3:]),
            ]:
                report.x, report.y, report.z = xyz
                report.sequence = seq
                for stamp in [report.timestamp, report.tsDevice]:
                    stamp.sec, stamp.nsec = divmod(round(t * 1e9), 10**9)
            seq += 1
            packets.append(packet)
            continue
        data = dai.IMUData()
        data.packets = packets
        inputs[2].send(data)
        packets = []
        for i, (k, m) in enumerate(cameras):
            img = dai.ImgFrame()
            img.setFrame(pair[i].copy())
            img.setType(dai.ImgFrame.Type.GRAY8)
            img.setWidth(640)
            img.setHeight(400)
            img.setTimestamp(timedelta(seconds=t))
            img.setTimestampDevice(timedelta(seconds=t))
            img.setSequenceNum(seq)
            ext = dai.Extrinsics()
            ext.setTransformationMatrix(
                (cameras[0][1] @ np.linalg.inv(m)).tolist(), dai.LengthUnit.METER
            )
            ext.toCameraSocket = dai.CameraBoardSocket.CAM_B
            meta = dai.ImgTransformation()
            meta.setSourceSize(640, 400)
            meta.setSize(640, 400)
            meta.setIntrinsicMatrix(k)
            meta.setExtrinsics(ext)
            img.setTransformation(meta)
            inputs[i].send(img)
        time.sleep(0.05)
        for pose in output.tryGetAll():
            print(pose.getTimestamp(), pose.transform.matrix, flush=True)
    time.sleep(1)
    for pose in output.tryGetAll():
        print(pose.getTimestamp(), pose.transform.matrix, flush=True)
    pipeline.stop()


def probe(name):
    import depthai as dai

    print(dai.__version__, name, flush=True)
    if name == "BasaltVIO":
        basalt(sys.stdin.buffer)
        return
    pipeline = dai.Pipeline(False)
    node = pipeline.create(getattr(dai.node, name))
    node.setUseFeatures(False)
    third = node.imu if name == "RTABMapVIO" else node.odom
    queues = [port.createInputQueue() for port in (node.rect, node.depth, third)]
    queues.append(node.transform.createOutputQueue())
    pipeline.start()
    print("Started only. Missing rectified image and metric depth", flush=True)
    pipeline.stop()


if __name__ == "__main__":
    import resource

    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    probe(sys.argv[1])
