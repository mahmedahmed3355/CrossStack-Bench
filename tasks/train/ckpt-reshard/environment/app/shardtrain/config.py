"""Fixed settings. Do not change: the checkpoints and the documents depend on them."""

IN_FEATURES = 8
HIDDEN = 30
SAMPLES = 1024           # samples per epoch
GLOBAL_BATCH = 32        # samples per step, over all ranks together
LR = 0.01
BETAS = (0.9, 0.999)
EPS = 1e-8
