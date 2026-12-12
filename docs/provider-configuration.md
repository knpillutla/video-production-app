# Private provider configuration

The server reads `providers.local.json`, mounted read-only in Docker. It is excluded from Git and build contexts. Use the secret-free `providers.example.json` as a template. In hosted deployments, mount a private secret file (for example from a vault); do not serve it as a web asset.

Routes are independent:

```json
"roles": {
  "lyrics": {"platform": "openai", "model": "gpt-6.1-sol", "enabled": false},
  "music": {"platform": "musicapi", "model": "sonic-v6", "enabled": false},
  "image": {"platform": "openai", "model": "gpt-image-2.6-sunburst", "enabled": false},
  "video": {"platform": "fal", "model": "fal-ai/kling-video/v2.5-turbo/pro/image-to-video", "enabled": false},
  "lip_sync": {"platform": "fal", "model": "fal-ai/sync-lipsync/v2", "enabled": false}
}
```

**MusicAPI.ai is the default music provider. OpenAI is the default lyrics provider.** Set lyrics platform to `gemini` to use Gemini. Set music platform to `elevenlabs` (for example `music_v1`) or `stability` (`stable-audio-2.5` or `stable-audio-2`) to switch music generation. Configure the matching key in `platforms.<platform>.api_key`; do not paste keys into prompts or the UI.

Use the selected route's **`enabled` flag** to switch it on or off. Keep models, keys and prices saved when it is off. Generation still requires an explicit per-request paid approval and workspace budget.

Model-based budget pricing is bundled with the app and does **not expire**. Manual pricing and `verified_on` are optional; there is no recurring ninety-day revalidation gate. Missing/null prices use the catalog automatically. Supported provider/model changes select the matching catalog entry, so prices do not need to be removed when switching providers. [Pricing catalog and assumptions](provider-pricing.md).

Optional overrides live in `pricing`. Use an exact `platform/model` key or the existing `platform_role` key (`openai_lyrics`, `musicapi_music`, `fal_video`, etc.). An override's optional `model` binds it to that model; a different model uses its own catalog rate. Exact-model overrides take precedence. A legacy role override without `model` intentionally applies to that role's models. Rates are retained while disabled. `verified_on` records provenance only and never disables a route. `basis`, `source` and `note` distinguish published rates, studio estimates and custom account costs. Do not put secrets in these fields: they are displayed by the Providers page.

MusicAPI media downloads use `platforms.musicapi.media_hosts`, an exact HTTPS CDN hostname allowlist. Add a provider-returned host only after verifying it is the expected delivery CDN. A failed download can resume its existing task without another generation charge.

`services.google_oauth` and `services.azure_blob` are wired to their existing integrations; JSON credentials take precedence, with legacy environment settings as a fallback. YouTube OAuth credentials, the Fernet token-encryption key and the default-off public publishing gate live under `services.youtube_oauth`; Phase 7 implements authorized publishing. See [Phase 7 setup](phase7.md). Images, video and lip-sync use the Phase 5 adapters described below.

The Providers page reports platforms, models, route status, pricing readiness and key presence. It never returns key values. Requests already submitted retain their provider snapshot; changing routing does not redirect an existing task to another provider.

See [Phase 3 workflow and recovery](phase3.md) for cost approval and reconciliation details.

## Phase 5 visual generation

Image, video and lip-sync adapters are now implemented. Set `roles.image.platform` to `openai` or `fal`; configure `roles.video` and `roles.lip_sync` for `fal`. The supported endpoint/model constraints, approved-reference requirements and review limits are documented in [phase5.md](phase5.md). Model choices are independent from `roles.lyrics` (OpenAI default) and `roles.music` (MusicAPI.ai default).

Image, video and lip-sync pricing is provided automatically. OpenAI image generation is token-billed, so the catalog's per-generation amount is explicitly a **studio reserve**, not a fixed provider tariff. MusicAPI USD reserves are plan-dependent estimates; actual operation credits and invoices are authoritative. The UI shows the resolved price basis and assumptions. [Detailed pricing](provider-pricing.md).

fal results use an exact `platforms.fal.media_hosts` allowlist (example defaults `fal.media`, `v3.fal.media`). Add another actual delivery host only after verifying it with the provider; redirects, private addresses and arbitrary result hosts are rejected. Reference inputs use private data URIs after explicit external-transfer approval. Never place credentials into media URLs.


Phase 7 YouTube configuration, OAuth scopes, encrypted token/session storage, explicit publication approval, recovery, 29-day connected-service cache expiry and deletion are documented in [Phase 7](phase7.md). Keep the scheduler running and apply deletion to operator-managed backups. Live Google authorization and publication have not been verified.
