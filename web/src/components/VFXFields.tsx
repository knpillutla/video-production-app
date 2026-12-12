import { useEffect, useRef, useState } from "react";
export type VFXValues = {
  video_type?: string;
  vfx_preset?: string;
  vfx_intensity?: string;
  camera_motion?: string;
  image_transition?: string;
};
export function readVFX(form: FormData) {
  return Object.fromEntries(
    ["vfx_preset", "vfx_intensity", "camera_motion", "image_transition"].map(
      (key) => [
        key,
        form.get(key) ||
          (key === "image_transition"
            ? "crossfade"
            : key === "vfx_intensity"
              ? "high"
              : key === "vfx_preset"
                ? "auto"
                : "none"),
      ],
    ),
  );
}
export function VFXFields({ values = {} }: { values?: VFXValues }) {
  const ref = useRef<HTMLFieldSetElement>(null);
  const [motion, setMotion] = useState(
    !!values.video_type && values.video_type !== "still",
  );
  useEffect(() => {
    const form = ref.current?.closest("form");
    const update = () => {
      const type =
        (form?.querySelector('[name="video_type"]') as HTMLSelectElement | null)
          ?.value ||
        values.video_type ||
        "still";
      setMotion(type !== "still");
    };
    update();
    form?.addEventListener("change", update);
    return () => form?.removeEventListener("change", update);
  }, [values.video_type]);
  return (
    <fieldset ref={ref}>
      <legend>Video motion & VFX</legend>
      <div className="form-row">
        <label>
          VFX preset
          <select
            aria-label="VFX preset"
            name="vfx_preset"
            defaultValue={values.vfx_preset || "auto"}
          >
            {[
              ["auto", "Auto — match song context"],
              ["none", "None"],
              ["cinematic", "Cinematic grade & fine grain"],
              ["warm_glow", "Warm glow & drifting lights"],
              ["golden_light", "Devotional golden light"],
              ["sacred_embers", "Sacred embers & rhythmic aura pulse (High-Energy)"],
              ["cosmic_stardust", "Cosmic stardust & celestial aura (Shiva / Vishnu / Space)"],
              ["divine_petals", "Divine petals & golden motes (Devotional / Bhajan)"],
              ["fantasy", "Fantasy sparkles"],
              ["rain", "Rain"],
              ["snow", "Snow"],
              ["petals", "Drifting petals"],
              ["visualizer", "Audio-reactive waveform"],
            ].map(([key, label]) => (
              <option key={key} value={key}>
                {label}
              </option>
            ))}
          </select>
        </label>
        <label>
          VFX intensity
          <select
            aria-label="VFX intensity"
            name="vfx_intensity"
            defaultValue={values.vfx_intensity || "high"}
          >
            <option value="low">Low — subtle</option>
            <option value="medium">Medium</option>
            <option value="high">High</option>
          </select>
        </label>
        <label>
          Camera motion
          <select
            aria-label="Camera motion"
            name="camera_motion"
            defaultValue={values.camera_motion || "none"}
          >
            <option value="none">None — static framing</option>
            <option value="slow_zoom">Slow cinematic zoom</option>
          </select>
        </label>
        <label>
          Image transition
          {motion ? (
            <>
              <input type="hidden" name="image_transition" value="crossfade" />
              <input
                aria-label="Image transition"
                value="Silky cinema cross-dissolves (dynamic pacing)"
                readOnly
              />
            </>
          ) : (
            <select
              aria-label="Image transition"
              name="image_transition"
              defaultValue={values.image_transition || "crossfade"}
            >
              <option value="crossfade">Soft crossfade</option>
              <option value="cut">Cut</option>
            </select>
          )}
        </label>
      </div>
      <small>
        Auto selects a restrained effect from the theme, subject, world, mood
        and brief. Review the resolved preset before approving. Effects render
        locally without an extra model charge. Camera motion and transitions are
        separate controls; a crossfade needs multiple images.
      </small>
    </fieldset>
  );
}
