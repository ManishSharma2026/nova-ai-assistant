# Training your own Nova model

## What this actually gets you

Fine-tuning teaches **style and format**, not knowledge. A fine-tuned 3B will
not out-think Gemini and will not know more facts.

What it *will* do is Nova's specific job — her voice, and routing your 24
tools correctly — which generic small models are mediocre at. The point is
that **your local fallback stops being a downgrade**, so when Gemini's daily
quota runs out at 3pm, Nova keeps working properly instead of turning into a
chatbot that has forgotten how to check your calendar.

It also means one part of this is genuinely, uncopyably yours.

## What it will not do

- Make a small model smarter in general
- Teach it facts about your life (that is what `memory.py` is for)
- Replace Gemini for reasoning or drafting

If you fine-tune expecting a smarter model, you will be disappointed. Expect a
*more obedient* one.

---

## 1. Build the dataset

```bash
python3 train/build_dataset.py
```

Blends three sources:

| source | quality | volume |
|---|---|---|
| Real turns from `nova_memory.json` | best | dozens |
| Synthetic from your tool registry | good | hundreds |
| Distilled phrasings from Gemini | good | as many as you want |

Real exchanges are weighted 3x — they are what you actually say.

The synthetic set alone gives ~120 examples, which is **not enough**. Under
roughly 400 a LoRA overfits and comes out worse than the base model. Top it
up:

```bash
export GEMINI_API_KEY=...
python3 train/build_dataset.py --distil 600
```

That asks Gemini for more ways you might phrase each request, then trains the
small model to imitate it. Distillation is why you do not have to collect logs
for a year first.

Note the `CHAT_ONLY` examples in the script — requests that must *not* produce
a tool call. Without them the model learns to fire tools at everything,
including "thanks".

## 2. Train

On Apple Silicon, MLX runs natively — no cloud, no GPU rental:

```bash
pip install mlx-lm
mlx_lm.lora \
  --model Qwen/Qwen2.5-3B-Instruct \
  --train \
  --data train/data \
  --iters 600 \
  --batch-size 4 \
  --lora-layers 16
```

Roughly 20–40 minutes on an M-series Mac. LoRA trains a small adapter rather
than the whole model, so it fits in memory and takes minutes instead of days.

**Base model choice:** `Qwen2.5-3B-Instruct` is the sensible starting point —
it already handles tool calling, and 3B leaves room for Whisper and TTS
alongside it. Go to 7B only if you have 16GB+ and find 3B genuinely lacking.

## 3. Test before you trust it

```bash
mlx_lm.generate \
  --model Qwen/Qwen2.5-3B-Instruct \
  --adapter-path adapters \
  --prompt "what's on my calendar tomorrow"
```

Check it emits a tool call and not prose. Then check it *does not* emit one
for "thanks" — that failure mode is the usual sign of overfitting.

## 4. Point Nova at it

```bash
mlx_lm.fuse --model Qwen/Qwen2.5-3B-Instruct --adapter-path adapters \
            --save-path ./nova-3b
# convert to GGUF for Ollama, then:
ollama create nova -f Modelfile
export NOVA_OLLAMA_MODEL=nova
```

Now `NOVA_PROVIDER_ORDER=gemini,groq,nova` falls back to *your* model.

---

## Honest expectations

**Likely:** tool routing improves noticeably over stock Qwen. Nova's voice
comes through without needing the persona in every prompt, which saves
tokens on every single request.

**Possible:** it gets worse. Small datasets overfit. Keep the base model
around and compare them properly rather than assuming the fine-tune won it.

**The real unlock is time.** Every conversation is logged to
`nova_memory.json`. In six months you will have thousands of *real* exchanges,
and a model trained on those is something nobody else can reproduce — not
because the technique is secret, but because the data is yours.

Retrain quarterly. The dataset is the moat, not the model.
