"""Bundled budget rates checked 2026-11-05; estimates are not provider invoices."""

CHECKED_ON = "2026-11-05"
OPENAI = "https://developers.openai.com/api/docs/pricing"
GEMINI = "https://ai.google.dev/gemini-api/docs/pricing"
MUSICAPI = "https://musicapi.ai/pricing"
ELEVEN = "https://elevenlabs.io/pricing/api"
STABILITY = "https://docs.stability.ai/pricing"
K25 = "fal-ai/kling-video/v2.5-turbo/pro/image-to-video"
K21 = "fal-ai/kling-video/v2.1/standard/image-to-video"
CATALOG = {}


def add(platform, models, source, basis="published", note="", **rates):
    for model in models:
        CATALOG[platform + "/" + model] = {
            "model": model,
            "verified_on": CHECKED_ON,
            "basis": basis,
            "source": source,
            "note": note,
            **rates,
        }


add('fal', ['fal-ai/flux-2/edit'], 'https://fal.ai/models/fal-ai/flux-2/edit',
    note='$0.012 per input/output megapixel; scene estimates count each reference as 1MP and reserve 2MP output.',
    usd_per_generation=0.012)
add('fal', ['fal-ai/kling-video/o3/standard/reference-to-video'],
    'https://fal.ai/models/fal-ai/kling-video/o3/standard/reference-to-video', 'estimate',
    'Conservative studio reserve of $0.30 per generated second with native audio disabled; not a verified fixed provider tariff. Actual account billing must be reconciled.',
    usd_per_second=0.30)


add("fal", ["fal-ai/z-image/turbo", "fal-ai/z-image/turbo/image-to-image"],
    "https://fal.ai/models/fal-ai/z-image/turbo", "estimate",
    "$0.005 per megapixel; studio reserves one megapixel per 1280x768 image. Eight inference steps; prompt expansion disabled. No multiplier.",
    usd_per_generation=0.005)


add(
    "openai",
    ["gpt-6.1-sol", "gpt-6-sol"],
    OPENAI,
    note="Standard text rate for short prompts; cached, priority and long-context rates differ.",
    input_usd_per_million=2,
    output_usd_per_million=10,
)
add("openai", ["gpt-6-luna"], OPENAI, input_usd_per_million=0.1, output_usd_per_million=0.5)
add("openai", ["gpt-6-astra"], OPENAI, input_usd_per_million=10, output_usd_per_million=50)
add(
    "gemini",
    ["gemini-2.5-flash"],
    GEMINI,
    note="Paid standard text input/output; output includes thinking tokens.",
    input_usd_per_million=0.3,
    output_usd_per_million=2.5,
)
add("gemini", ["gemini-2.5-flash-lite"], GEMINI, input_usd_per_million=0.1, output_usd_per_million=0.4)
for model, reserve in [
    ("gpt-image-2.6-sunburst", 1),
    ("gpt-image-2.6-flare", 1),
    ("gpt-image-2.5-sunburst", 1),
    ("gpt-image-2.5-flare", 1),
    ("gpt-image-2", 0.5),
    ("gpt-image-1.5", 0.5),
    ("gpt-image-1-mini", 0.25),
]:
    add(
        "openai",
        [model],
        OPENAI,
        "estimate",
        "Studio USD reserve per single 1536x1024 low-quality image, including reference input allowance. Token-based billing varies with references and usage; this is not a fixed OpenAI tariff or cost ceiling.",
        usd_per_generation=reserve,
    )
add(
    "musicapi",
    [
        "sonic-v6",
        "sonic-v6-wild",
        "sonic-v6-mini",
        "sonic-v5-5",
        "sonic-v5",
        "sonic-v4-5-plus",
        "sonic-v4-5",
        "sonic-v4",
        "sonic-v3-5",
    ],
    MUSICAPI,
    "estimate",
    "Studio reserve per generation call returning two songs. Published create operation is 20 credits; dollar value depends on subscription/top-up plan. Legacy IDs may map to v6.",
    usd_per_generation=0.25,
)
add(
    "elevenlabs",
    ["music_v1", "music_v2", "music_v2_5"],
    ELEVEN,
    note="Public Music rate $0.15/minute converted to seconds; account terms, minimums and taxes may differ.",
    usd_per_second=0.0025,
)
add(
    "stability",
    ["stable-audio-2.5"],
    STABILITY,
    note="8 credits per generation at $0.01/credit.",
    usd_per_generation=0.08,
)
add(
    "stability",
    ["stable-audio-2"],
    STABILITY,
    "estimate",
    "Legacy-model reserve based on current Stable Audio 2.5 rate; not a verified legacy tariff.",
    usd_per_generation=0.08,
)
add(
    "fal",
    ["fal-ai/flux/dev/image-to-image"],
    "https://fal.ai/models/fal-ai/flux/dev/image-to-image",
    "estimate",
    "$0.03 per rounded-up megapixel; reserve assumes at most three megapixels for the studio image path.",
    usd_per_generation=0.09,
)
add(
    "fal",
    [K25],
    "https://fal.ai/models/" + K25,
    note="5 or 10 seconds, $0.07/output second.",
    usd_per_second=0.07,
)
add(
    "fal",
    ["fal-ai/veo3.1/fast/image-to-video", "fal-ai/veo3.1/fast/first-last-frame-to-video"],
    "https://fal.ai/models/fal-ai/veo3.1/fast/image-to-video",
    note="Google Veo 3.1 Fast (4s/6s/8s, audio off), $0.10/output second.",
    usd_per_second=0.10,
)
add(
    "fal",
    [K21],
    "https://fal.ai/models/" + K21,
    "estimate",
    "Deprecated endpoint; last displayed $0.056/second. Select Kling 2.5 for new work.",
    usd_per_second=0.056,
)
add(
    "fal",
    ["fal-ai/kling-video/lipsync/audio-to-video"],
    "https://fal.ai/models/fal-ai/kling-video/lipsync/audio-to-video",
    note="Kling LipSync audio-to-video is $0.014 per 5-second increment (~$0.0028/sec).",
    usd_per_second=0.003,
)
add(
    "fal",
    ["fal-ai/sync-lipsync/v2"],
    "https://fal.ai/models/fal-ai/sync-lipsync/v2",
    note="Standard lipsync-2 is $3/minute, converted to seconds; not the Pro variant.",
    usd_per_second=0.05,
)


def catalog_price(platform, model, role):
    exact = CATALOG.get(platform + "/" + model)
    if exact:
        return dict(exact)
    # Unknown configurable text/image models remain usable with a conspicuous reserve,
    # rather than silently reusing another model's published price.
    if platform in {"openai", "gemini"} and role in {"lyrics", "text", "image"}:
        rates = (
            {"usd_per_generation": 2}
            if role == "image"
            else {"input_usd_per_million": 10, "output_usd_per_million": 50}
        )
        return {
            "model": model,
            "verified_on": CHECKED_ON,
            "basis": "estimate",
            "source": OPENAI if platform == "openai" else GEMINI,
            "note": "Studio fallback reserve for an unlisted model, not a published provider rate. Override for account-specific costs.",
            **rates,
        }
    return None
