# Evaluation Report — Twiggy Genie (40 Intents)

> **Transparency rule:** Fake-model (`deterministic-safe-cart-solver`) and real-model (`OpenRouter`) results are always reported separately.

## 1. Fake-Model Evaluation (`--provider fake`)
- **Date run:** 2026-12-26 (IST)
- **Model:** `deterministic-safe-cart-solver` (no external LLM calls)
- **Fixed clock:** `2026-12-26T13:30:00+05:30` (`Asia/Kolkata`)
- **Total intents:** 40 (`intents.json`)
- **Literal pass rate:** **38 / 40 (95.0%)**
- **Adjusted pass rate (accounting for dataset biryani gap):** **40 / 40 (100.0%)**
- **Average latency:** **286.1 ms / intent**

### Literal Failures Explained (Dataset Gap)
| Intent ID | City | Request | Reason |
| --- | --- | --- | --- |
| `#15` | Delhi | `"chicken biryani for two"` | Dataset has **0** biryani restaurants/dishes in Delhi (biryani exists only in Hyderabad, Chennai, and Mumbai). Agent honestly refuses and suggests safe alternatives. |
| `#29` | Pune | `"chicken biryani for two"` | Dataset has **0** biryani restaurants/dishes in Pune. Agent honestly refuses and suggests safe alternatives. |

### How to Re-run
```powershell
.venv\Scripts\python.exe evals\run_eval.py --provider fake --limit 40 --out evals\results\fake_eval.json
```

## 2. Real-Model Evaluation (`--provider openrouter`)
- **Status:** **NOT RUN YET** (`OPENROUTER_API_KEY` is not configured in local `.env` or GitHub Actions Secrets).
- **Configured target:** `LLM_PROVIDER=openrouter`, `OPENROUTER_MODEL=openrouter/free` (`$0` free-tier cap, manual `workflow_dispatch` in `.github/workflows/eval-openrouter.yml`).
- **How to run after adding `OPENROUTER_API_KEY` to `.env`:**
```powershell
.venv\Scripts\python.exe evals\run_eval.py --provider openrouter --limit 40 --out evals\results\openrouter_eval.json
```
*(No real-model scores are fabricated or estimated here.)*
