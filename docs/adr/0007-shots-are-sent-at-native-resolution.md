# Shots are sent at native resolution, without downscaling

A Shot is sent as the portal produced it: PNG, native resolution, no resizing
and no JPEG conversion. Only an absurd input (over ~4 MiB) is downscaled.

## Considered Options

Downscaling to a 1536px max edge is the obvious optimisation, so its absence
needs explaining. Measured against this backend (`qwen3.8-27b@q6_k_xl`):

| Image | PNG | Prompt tokens |
| --- | --- | --- |
| 900x300 | 16 KiB | 318 |
| 1280x720 | 196 KiB | 975 |
| 3072x1728 | 499 KiB | 4135 |
| 3840x2160 | 635 KiB | 4135 |

The server caps resolution internally: 4K and 3072px cost identical tokens.
Downscaling therefore saves bandwidth we have in abundance on a LAN, while
costing the sharpness of small text — which is the main thing anyone screenshots
for a model to read. JPEG was rejected for the same reason: its artefacts fall
hardest on text and UI edges.

Re-measure before reversing this: the numbers depend on the server's own image
preprocessing, not on anything in this codebase.
