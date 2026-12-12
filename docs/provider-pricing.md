# Provider pricing and simple enable flags

Pricing checked November 5, 2026. `providers.local.json` contains the current defaults; `backend/src/musicstudio/pricing_catalog.py` contains the bundled model catalog. Set `roles.<role>.enabled` to true/false to turn a route on/off. Keep credentials, model IDs and prices saved. All existing enabled flags were preserved in this update.

No date expiry, manual verification cycle or price deletion is required. Omitting the entire pricing section is supported: model-specific catalog values are used automatically. Optional exact-model (`platform/model`) and legacy role (`platform_role`) overrides remain available. An override with `model` applies only to that model. A new model uses its own catalog entry or a clearly marked fallback reserve for configurable OpenAI/Gemini text/image models. Unsupported adapters still fail validation; a price entry is not a promise of model availability.

| Provider/model | Default budget amount | Basis |
| --- | --- | --- |
| OpenAI GPT-6.1 Sol / GPT-6 Sol | $2 input, $10 output per million text tokens | Published standard short-prompt rate |
| OpenAI GPT-6 Astra | $10 input, $50 output per million text tokens | Published standard short-prompt rate |
| OpenAI GPT-6 Luna | $0.10 input, $0.50 output per million text tokens | Published standard rate |
| Gemini 2.5 Flash | $0.30 input, $2.50 output per million text tokens | Published paid standard rate |
| Gemini 2.5 Flash-Lite | $0.10 input, $0.40 output per million text tokens | Published paid standard rate |
| OpenAI GPT Image 2.6/2.5 Sunburst and Flare | $1 per image | **Studio reserve**, not a provider tariff; output and references are token-billed |
| OpenAI GPT Image 2 / 1.5 | $0.50 per image | **Studio reserve** |
| OpenAI GPT Image 1 Mini | $0.25 per image | **Studio reserve** |
| MusicAPI Sonic models | $0.25 per generation call | **Studio reserve**; a create call costs 20 credits and returns two songs; USD varies by account plan |
| ElevenLabs Music v1/v2/v2.5 | $0.0025 per second ($0.15/minute) | Public Music rate; account minimums/terms may differ |
| Stable Audio 2.5 | $0.08 per generation | Published eight credits at $0.01/credit |
| Stable Audio 2 | $0.08 per generation | **Legacy-model reserve** based on 2.5 pricing |
| fal FLUX dev image-to-image | $0.09 per image | **Reserve** for up to three rounded-up megapixels at $0.03/MP |
| fal Kling 2.5 Turbo Pro image-to-video | $0.07 per second | Published rate; 5/10 second outputs |
| fal Sync Lipsync v2 | $0.05 per second | Published $3/minute for standard lipsync-2 |

OpenAI image reserves assume the existing single-image, 1536×1024, low-quality rendering path and an allowance for references. Inputs, output quality and token use can change actual charges; a reserve is not a guaranteed maximum. Unknown configurable text models use an explicitly labeled reserve of $10 input/$50 output per million tokens; unknown GPT Image models use a $2/image reserve. These are studio budget choices, not invented supplier quotes.

The catalog covers every currently implemented music/media adapter and the listed text models. Deprecated Kling 2.1 pricing is retained for old records, but the configured default now uses compatible Kling 2.5. The provider's endpoint schema, current eligibility and invoice are authoritative. Catalog rates are bundled snapshots, **not automatic live billing synchronization**. They remain usable as estimates even as they age; future catalog updates or optional account overrides can adjust budgeting without disabling services.

Generation proposals snapshot rates and their provenance. Approval, workspace budget reservations, immutable submitted-provider snapshots and invoice reconciliation remain in place. Disabling a route prevents future work without deleting its prices; re-enabling it reuses them. Changing a provider/model or its budget estimate can invalidate an unsent proposal and require a new approval; already-submitted tasks are reconciled rather than resubmitted blindly.

Official references: [OpenAI pricing](https://developers.openai.com/api/docs/pricing), [OpenAI GPT-6.1 Sol](https://developers.openai.com/api/docs/models/gpt-6.1-sol), [OpenAI GPT-6 Astra](https://developers.openai.com/api/docs/models/gpt-6-astra), [Gemini pricing](https://ai.google.dev/gemini-api/docs/pricing), [MusicAPI plans](https://musicapi.ai/pricing), [MusicAPI operation credits](https://docs.musicapi.ai/credits-usage-guide), [ElevenLabs API pricing](https://elevenlabs.io/pricing/api), [Stability pricing](https://docs.stability.ai/pricing), [fal FLUX](https://fal.ai/models/fal-ai/flux/dev/image-to-image), [fal Kling 2.5](https://fal.ai/models/fal-ai/kling-video/v2.5-turbo/pro/image-to-video), [fal Lipsync](https://fal.ai/models/fal-ai/sync-lipsync/v2).
