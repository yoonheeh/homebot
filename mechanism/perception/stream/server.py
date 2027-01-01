from camera import CONFIG, Frames
import cv2
import numpy as np
import select
import socket
from flask import Flask, Response, has_request_context, request

app = Flask(__name__)


class Viewer:
    def __init__(self, stream, convert):
        self.frames = Frames(CONFIG["pipeline"][stream + "_key"])
        self.convert = convert
        self.client = (
            request.environ.get("werkzeug.socket") if has_request_context() else None
        )

    def __iter__(self):
        return self

    def disconnected(self):
        # Werkzeug cannot observe a failed write when frames are absent or
        # rejected by the decoder. Peek without consuming any HTTP data.
        if self.client is None:
            return False
        try:
            readable, _, _ = select.select([self.client], [], [], 0)
            return bool(readable) and not self.client.recv(1, socket.MSG_PEEK)
        except (OSError, ValueError):
            return True

    def __next__(self):
        while True:
            if self.disconnected():
                self.close()
                raise StopIteration
            try:
                data = self.frames.recv(timeout=0.15 if self.client else None)
            except TimeoutError:
                continue
            except InterruptedError:
                raise StopIteration from None
            image = self.convert(data)
            if image is None:
                continue
            success, encoded = cv2.imencode(
                ".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 70]
            )
            if success:
                return (
                    b"--frame\r\nContent-Type: image/jpeg\r\n\r\n"
                    + encoded.tobytes()
                    + b"\r\n"
                )

    def close(self):
        self.frames.close()


def rgb_image(data):
    if len(data) != 640 * 400 * 3 // 2:
        return None
    nv12 = np.frombuffer(data, dtype=np.uint8).reshape((600, 640))
    return cv2.cvtColor(nv12, cv2.COLOR_YUV2BGR_NV12)


def depth_image(data):
    if len(data) != 640 * 480 * 2:
        return None
    depth = np.frombuffer(data, dtype=np.uint16).reshape((480, 640))
    normalized = cv2.normalize(depth, None, 0, 255, cv2.NORM_MINMAX, dtype=cv2.CV_8U)
    colorized = cv2.applyColorMap(normalized, cv2.COLORMAP_JET)
    colorized[depth == 0] = [0, 0, 0]
    return colorized


def stream_rgb():
    return Viewer("rgb", rgb_image)


def stream_depth():
    return Viewer("depth", depth_image)


# --- Flask Routes ---


@app.route("/rgb")
def rgb_feed():
    return Response(stream_rgb(), mimetype="multipart/x-mixed-replace; boundary=frame")


@app.route("/depth")
def depth_feed():
    return Response(
        stream_depth(), mimetype="multipart/x-mixed-replace; boundary=frame"
    )


@app.route("/")
def dashboard():
    """A simple HTML dashboard to view both streams side-by-side."""
    return """
    <html>
        <head>
            <title>Homebot Vision</title>
            <style>
                body { background-color: #121212; color: white; text-align: center; font-family: sans-serif; }
                .container { display: flex; justify-content: center; gap: 20px; margin-top: 20px; }
                img { border: 2px solid #555; border-radius: 8px; }
            </style>
        </head>
        <body>
            <h2>Homebot Vision Dashboard</h2>
            <div class="container">
                <div>
                    <h3>RGB Camera</h3>
                    <img src="/rgb" width="640" height="400">
                </div>
                <div>
                    <h3>Depth Map</h3>
                    <img src="/depth" width="640" height="400">
                </div>
            </div>
        </body>
    </html>
    """


if __name__ == "__main__":
    print("Starting Vision Dashboard at http://0.0.0.0:5000/")
    app.run(host="0.0.0.0", port=5000, threaded=True)
