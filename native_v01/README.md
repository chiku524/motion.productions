# Motion Productions native video v0.1

This standalone experiment learns one shaded ball in free fall and one rebound. It uses no
pretrained parameters, Wan code, adapters, external footage, network services or production data.
It does not accept prose. There is no change to the photoreal renderer.

## Run

Use Python 3.10+ with PyTorch 2.6+ (tested with 2.11.0+cu128), imageio and imageio-ffmpeg.
Use a CUDA-enabled PyTorch build for GPU training. From this directory, choose a fresh output
folder and run the following commands. For CPU training use --device cpu.

```sh
python train.py ../output/native-v01 --device cuda --steps 5000
python check.py ../output/native-v01/native-v01.pt
python render.py example.json ../output/native-v01/ball.mp4 --weights ../output/native-v01/native-v01.pt
python render.py example.json ../output/native-v01/target.mp4 --reference
```

If using the bundled local download, extract it and run `python check.py native-v01.pt`
and `python render.py example.json demo.mp4 --weights native-v01.pt` from the extracted folder.
The reference option renders procedural ground truth for comparison. Never use it as model output.

Training saves latest.pt by atomic replacement every 500 steps and at completion. To recover,
repeat the original training command with --resume on the same device and software version.
It restores the optimizer, step and training sample generator. The learning rate follows the
original cosine schedule. A crash before the first save requires a fresh directory. Use only
trusted checkpoints. Keep all checkpoints outside source control.

## Interface and assumptions

Both renderers accept example.json and emit 16 RGB frames at 128 × 128, encoded at 8 fps.
Horizontal endpoints range from 18 to 109 pixels. Drop height is 42–84 pixels above rest,
radius is 8–15 pixels and the rebound coefficient is 0.50–0.85. Each RGB channel is 0.2–1.0.
The implicit floor is at y=116. Time is normalised to end on second contact, so this does
not model fixed real-world gravity across clips.

* The training simulator samples 128 independent scene specifications per update. A ballistic
  curve provides centre labels. A fixed directional light supplies colour and silhouette labels
  at 64 sampled points per scene. Targets are generated on demand.
* One multilayer perceptron predicts all 16 centres from five scene parameters. A second
  predicts RGB and opacity from ball-relative coordinates and requested colour. Training uses
  separate supervision for these heads. At inference, the predicted path positions the field
  over a fixed dark background. The renderer supplies the spatial transform and compositing.
* The 19,748 parameters start from seed 524. Training samples use seed 5241. Evaluation uses
  64 scenes from seed 90210, outside the training stream. CPU and GPU streams can differ.

## First experiment

5,000 AdamW updates on an RTX 5060 Ti. The final state was reloaded before evaluation.
Metrics cover 1,024 uncompressed synthetic frames in the training parameter range.

| Metric | Random | Trained |
| --- | ---: | ---: |
| Mean centre error, px | 31.480 | 0.149 |
| 95th percentile centre error, px | 53.668 | 0.594 |
| Mean visible mask intersection over union | 0.0273 | 0.9818 |
| Mean absolute RGB error on target foreground, 0–1 | 0.1710 | 0.0131 |

Centre errors measure path predictions. The mask uses a maximum absolute channel difference
from background above 0.045, so very dark regions can be missed. These numbers measure
imitation of a simple simulator. They do not demonstrate photorealism or general physics.
The simulator remains the exact reference for this task. Next, hold out combinations of shapes,
materials and lighting, then test occlusion, collisions and camera movement before real footage.

Run `python check.py` for lightweight reference and input tests. Providing a weights path
adds CPU quality checks. A separate local recovery trial interrupted a 502-step run after
checkpoint 500 and matched the uninterrupted final weights exactly on the test machine.
