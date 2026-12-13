# Sam, the virtual interviewer

Sam is not a real person. The photo and its mouth and eye variants were generated offline on a laptop CPU with
open models, then shipped as static files. Nothing is generated or sent anywhere while the app runs.

- Base portrait and variants: Realistic Vision V6.0 B1 (Stable Diffusion 1.5 fine-tune; CreativeML OpenRAIL-M,
  commercial use permitted), with the `stabilityai/sd-vae-ft-mse` VAE (MIT).
- Face landmarks for placing the mouth and eye regions: MediaPipe Face Mesh (Apache 2.0).

Files:

- `sam.jpg`: the base photo.
- `sam-mouth.png`: mouth shapes side by side (rest, small, mid, open, round, wide, smile). Transparent outside the
  repainted area, so each frame lays over the photo.
- `sam-eyes.png`: eye states side by side (open, half, closed, down).
- `sam.json`: image size, where each strip sits on the photo, the head ellipse and neck pivot used for nods and
  tilts, and the frame order.

`web/avatar.js` draws these with WebGL (a plain canvas when WebGL is off) and picks mouth shapes from the words
being spoken.
