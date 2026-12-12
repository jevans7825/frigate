# Enhance models

`realesr-general-x4v3.onnx` is the Real-ESRGAN "general x4 v3" model
(SRVGGNetCompact, about 1.2 million parameters) from
https://github.com/xinntao/Real-ESRGAN, release v0.2.5.0, converted from
`realesr-general-x4v3.pth` to ONNX (opset 13, float32, input and output are
RGB in 0 to 1, NCHW). Real-ESRGAN is released under the BSD 3-Clause license,
Copyright (c) 2021, Xintao Wang.

The Enhance button uses it only when "AI upscale" is chosen. It runs on the
CPU with onnxruntime.
