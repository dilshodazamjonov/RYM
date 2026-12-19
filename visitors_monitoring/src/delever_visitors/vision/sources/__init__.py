"""Video sources: recorded files, local webcams and RTSP streams.

Every source is a context manager exposing `open()` (returns
`SourceMetadata`), `frames()` (an iterator of `VideoFrame` in decode order)
and `close()`. Decoding goes through the small `Capture` interface in
`capture.py`, implemented with OpenCV and replaceable in tests.
"""
