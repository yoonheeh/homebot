# Training

## Data Collection
According to [lerobot training guide](https://huggingface.co/docs/lerobot/il_robots), it is recommended to collect at least 50 epsidoes of the same action. 
Use the [host deployment instructions](../README.md#deploying-the-host-programs) to copy control and the estimator. Stop the estimator before using control. On a Firefly with OAK-D access, the dynamic loader must already find the matching `libdepthai-core.so` and its dependencies, including OpenCV and `libdynamic_calibration.so`. The deployment commands copy programs and configuration only.

From the same checkout on the development machine, replace `user@host` with the same SSH destination throughout.

```sh
bazel run --config=arm64 //mechanism/perception/stream:deploy_oakd_streamer -- user@host
bazel run --config=arm64 //train/data_collector:deploy_data_collector -- user@host
```

**Check the camera format before recording.** The default OAK-D stream sends 640×400 NV12 frames. The Flask viewer can display them, but `data_collector` cannot decode them. For recording, use a publisher that sends 640×480 BGR or encoded images such as JPEG on `homebot/camera/rgb` in place of `oakd_streamer`. Verify that the recorder saves images before driving.

Run all local Zenoh peers on Firefly as the same user with the same `TMPDIR` (default `/tmp`). Use a separate terminal for each program.

1. For the OAK-D viewer, run `cd ~/homebot/bin && ./oakd_streamer` so it can read the deployed `vision_config.json`. Check `ldd ~/homebot/bin/oakd_streamer` for missing libraries if startup fails.
2. For recording with a compatible publisher, run `cd ~/homebot && bin/data_collector`, enter the episode prompt and press Enter. Press Enter again to stop recording. Episodes are saved under `~/homebot`.
3. For authorized driving with matching Pico firmware, run `cd ~/homebot && bin/control --mode real --port DEVICE` with the actual serial path. At the disarmed prompt type **!** then **Enter** and wait for **ARMED** before driving. Press **X** to quit. After command loss, rearm explicitly. See [command feedback and diagnostics](../pico_firmware/README.md#reading-the-logs).

Control and the recorder can start in either order. Control publishes `v_left` and `v_right` on the Zenoh key `homebot/control/wheels`. Each camera frame uses the latest received pair, initially zero. Motor output continues even if recording is unavailable.

The publisher listens at `$TMPDIR/homebot-<uid>-wheel/data.sock`. It removes its private directory on normal exit and can recover a complete socket and lock after a crash. A crash during setup or cleanup can leave incomplete files. If control keeps reporting a socket error, stop both programs, verify no other publisher is running and start both with the same new private temporary directory. Leave unknown files and links untouched.

### Check recording with a JPEG

To check the recorder without driving, replay the repository snapshot with the existing test publisher. Stop other camera publishers and the viewer first. From the development checkout build and copy the helper and JPEG to the same Firefly account as the recorder.

```sh
bazel build --config=arm64 //mechanism/perception/stream:camera_peer
scp bazel-bin/mechanism/perception/stream/camera_peer data/snapshot.jpg user@host:homebot/bin/
```

Start the recorder as in step 2 and enter a prompt. In another Firefly terminal run

```sh
cd ~/homebot/bin
size=$(wc -c < snapshot.jpg)
for i in $(seq 1 30); do
    printf 'r %s\n' "$size"
    cat snapshot.jpg
    sleep 0.1
done | ./camera_peer homebot/camera/rgb homebot/camera/depth
```

Press Enter in the recorder terminal. Check the new episode directory for JPEG files and matching rows in `metadata.csv`. This checks delivery of a known image. Live OAK-D frames still require an NV12 decoder in the recorder.

### Optional camera viewer

On Firefly, install [uv](../README.md#setting-up-the-environment) at `~/.local/bin/uv` and use Python 3.12 or 3.13. From the development checkout run

```sh
bazel run --config=arm64 //mechanism/perception/stream:deploy_flask_server -- user@host
```

This copies `server.py`, `camera.py`, `vision_config.json`, `pyproject.toml` and `uv.lock` to `~/homebot/flask_stream` and runs `uv sync` there. The project includes the Zenoh Python package. On Firefly run `cd ~/homebot/flask_stream && ~/.local/bin/uv run --locked server.py` with the same user and temporary directory as the streamer. The viewer listens on all interfaces. Use a trusted network and open `http://BOARD_IP:5000/`, `/rgb` or `/depth` with the board's address.

### Recorded episodes

With a compatible camera publisher, each recording creates a directory like this one.
```
├── episode_20260712_201928
│   ├── frame_00000.jpg
    ... more images ...
    ├── frame_01106.jpg
    └── metadata.csv
```

## Data Converter
### Prerequisite
1. Move the data from the edge device to your host machine
2. Note that you need python 3.12 or above to run make v3.0 LeRobot dataset
3. Need to setup HuggingFace account and produce a write-access token to upload dataset to HF.

### Converting to LeRobotDataset
To leverage LeRobot ecosystem, we can convert the collected data into `LeRobotDataset`. You can simply run the below script to run v3.0 dataset. 
```
uv run train/data_converter/lerobot_dataset_converter.py --raw_dir path/to/your/data
```

### Uploading to HuggingFace
You can upload the data to HuggingFace hub, so that you can use free notebooks like Colab and Kaggle to retrieve data easily from.
```
uv run train/data_converter/upload_to_huggingface.py --dataset_dir local/my_navigation_bot --huggingface_hub $YOUR_HF_USERNAME/$REPO
```

### Checking Integrity of the Training Pipeline
After recording some episodes (5 in my case), make sure to run the training pipeline, observe that the loss is decreasing in a meaningful way (note that with such small sample size, it will overfit and memorize the routes). 
TODO: add notebook


