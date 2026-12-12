import { useEffect, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { api, type Page, type Performer } from "../api";
import { Button, ErrorNotice } from "./ui";

export type LocationValue = {
  background: string;
  country: string;
  region: string;
  city: string;
  details: string;
};
export type CastValue = {
  performer_id?: string;
  identity_version_id?: string | null;
  member_id?: string | null;
  wardrobe: string;
};
export type SceneValues = {
  video_type?: string;
  scene_locations?: LocationValue[];
  cast_mode?: string;
  male_artist?: CastValue | null;
  female_artist?: CastValue | null;
  shot_seconds?: number;
  replacement_allowance_percent?: number;
};
export function readScenes(f: FormData) {
  const mode = String(f.get("cast_mode") || "scenery");
  const cast = (role: string) => ({
    performer_id: f.get(role + "-artist") || null,
    identity_version_id: null,
    member_id: null,
    wardrobe: String(f.get(role + "-wardrobe") || ""),
  });
  return {
    video_type: f.get("video_type") || "still",
    scene_locations: JSON.parse(String(f.get("scene_locations"))),
    cast_mode: mode,
    male_artist: ["male_solo", "duet"].includes(mode) ? cast("male") : null,
    female_artist: ["female_solo", "duet"].includes(mode)
      ? cast("female")
      : null,
    shot_seconds: Number(f.get("shot_seconds") || 5),
    replacement_allowance_percent: Number(
      f.get("replacement_allowance_percent") || 20,
    ),
  };
}
export function CastSelector({
  role,
  value,
}: {
  role: "male" | "female";
  value?: CastValue | null;
}) {
  const title = role === "male" ? "Male artist" : "Female artist";
  const [artist, setArtist] = useState(value?.performer_id || "");
  const artists = useQuery({
    queryKey: ["scene-artists"],
    queryFn: () => api<Page<Performer>>("/performers?limit=100"),
  });
  const loras = useQuery({
    queryKey: ["performer-loras", artist],
    queryFn: () =>
      api<Array<{ id: string; status: string; trigger_word: string }>>(
        `/performers/${artist}/loras`,
      ),
    enabled: !!artist,
  });
  const readyLora = loras.data?.find((l) => l.status === "ready");
  return (
    <div className="reference-card">
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "0.5rem" }}>
        <h3 style={{ margin: 0 }}>{title}</h3>
        {artist && readyLora && (
          <span
            className="badge"
            style={{ background: "rgba(34,139,34,0.14)", color: "#1b5e20" }}
          >
            LoRA ready
          </span>
        )}
      </div>
      <ErrorNotice error={artists.error} />
      <label>
        {title}
        <select
          name={role + "-artist"}
          aria-label={title + " library"}
          required
          value={artist}
          onChange={(e) => setArtist(e.target.value)}
        >
          <option value="">Select an artist</option>
          {artists.data?.items.map((a) => (
            <option key={a.id} value={a.id}>
              {a.name}
            </option>
          ))}
        </select>
      </label>
      <label>
        {title} wardrobe & hairstyle (optional)
        <textarea
          name={role + "-wardrobe"}
          maxLength={1000}
          defaultValue={value?.wardrobe || ""}
          placeholder="Leave blank to automatically vary modest romantic outfits, hairstyles & hand accessories per scene."
        />
      </label>
      <small>
        {artist
          ? readyLora
            ? `Automatically uses trained Character LoRA (${readyLora.trigger_word}) + saved portrait.`
            : "Automatically uses saved artist portrait. "
          : "Pick a saved artist ? LoRA and portraits are linked automatically. "}
        {artist && !readyLora && (
          <Link to={`/performers/${artist}`}>Train Character LoRA</Link>
        )}
      </small>
    </div>
  );
}
const emptyLocation = (): LocationValue => ({
  background: "Scenic landscape",
  country: "",
  region: "",
  city: "",
  details: "",
});
export function SceneFields({
  values = {},
  defaultType = "still",
  videoType,
  hideVideoFormat = false,
  hideCast = false,
  onVideoTypeChange,
}: {
  values?: SceneValues;
  defaultType?: string;
  videoType?: string;
  hideVideoFormat?: boolean;
  hideCast?: boolean;
  onVideoTypeChange?: (next: string) => void;
}) {
  const [internalType, setInternalType] = useState(values.video_type || defaultType);
  const type = videoType ?? internalType;
  const setType = (next: string) => {
    setInternalType(next);
    onVideoTypeChange?.(next);
  };
  const ref = useRef<HTMLFieldSetElement>(null);
  const [romantic, setRomantic] = useState(false);
  useEffect(() => {
    const form = ref.current?.closest("form");
    const update = () => {
      const theme = (
        form?.querySelector('[name="theme"]') as HTMLSelectElement | null
      )?.value;
      const mood = (
        form?.querySelector('[name="mood"]') as HTMLSelectElement | null
      )?.value;
      setRomantic(theme === "romance" || mood === "romantic");
    };
    update();
    form?.addEventListener("change", update);
    return () => form?.removeEventListener("change", update);
  }, []);
  const [mode, setMode] = useState(values.cast_mode || "scenery");
  const [locations, setLocations] = useState(
    values.scene_locations || [emptyLocation()],
  );
  const update = (i: number, key: keyof LocationValue, value: string) =>
    setLocations(
      locations.map((l, n) => (n === i ? { ...l, [key]: value } : l)),
    );
  return (
    <fieldset ref={ref}>
      <legend>{hideCast ? "Scenes & locations" : "Scenes, locations & on-screen artists"}</legend>
      {!hideVideoFormat && (
        <>
          <label>
            Video format
            <select
              aria-label="Video format"
              name="video_type"
              value={type}
              onChange={(e) => setType(e.target.value)}
            >
              <option value="still">Music video — Still images</option>
              <option value="motion_cinematic">
                Music video — Motion · Cinematic (unique shots)
              </option>
              <option value="motion_visualizer">
                Music video — Motion · Visualizer (repeating clips)
              </option>
            </select>
          </label>
          <p>
            {type === "motion_cinematic"
              ? "One unique storyboard image and motion clip per shot covers the full song. Scene count follows the approved master duration. Review images before approving motion costs."
              : type === "motion_visualizer"
                ? "Generate the selected number of scenes and repeat their motion clips across the song."
                : "One image stays static; multiple images rotate across the song, with optional VFX."}
          </p>
        </>
      )}
      {type !== "still" && (
        <div className="form-row">
          <label>
            Generated shot length
            <input name="shot_seconds" value={5} readOnly />
            <small>
              Every clip is 5 seconds. A 2-minute song uses 24 images and 24
              unique clips. The final clip is trimmed when needed.
            </small>
          </label>
          <label>
            Replacement take allowance (%)
            <input
              name="replacement_allowance_percent"
              type="number"
              min={0}
              max={50}
              defaultValue={values.replacement_allowance_percent ?? 20}
            />
          </label>
        </div>
      )}
      <input
        type="hidden"
        name="scene_locations"
        value={JSON.stringify(locations)}
      />
      <datalist id="scene-backgrounds">
        {[
          "Waterfall",
          "Snowy mountains",
          "Swiss Alps valley",
          "Mountain lake",
          "Flower meadow",
          "Beach",
          "Forest",
          "Desert",
          "Luxury city rooftop",
          "Historic city street",
          "Country village",
          "Palace garden",
          "Fantasy temple",
          "Scenic landscape",
        ].map((b) => (
          <option key={b} value={b} />
        ))}
      </datalist>
      <datalist id="scene-countries">
        {[
          "Switzerland",
          "India",
          "France",
          "Italy",
          "Austria",
          "Norway",
          "Iceland",
          "Japan",
          "United States",
          "United Kingdom",
          "United Arab Emirates",
          "New Zealand",
          "Canada",
        ].map((c) => (
          <option key={c} value={c} />
        ))}
      </datalist>
      {locations.map((l, i) => (
        <div key={i} className="reference-card">
          <h3>Location {i + 1}</h3>
          <div className="form-row">
            {(["background", "country", "region", "city"] as const).map((k) => (
              <label key={k}>
                {k === "background"
                  ? "Background"
                  : k === "country"
                    ? "Country"
                    : k === "region"
                      ? "Region / landmark"
                      : "City"}
                <input
                  value={l[k]}
                  required={k === "background"}
                  maxLength={k === "region" || k === "background" ? 120 : 100}
                  list={
                    k === "background"
                      ? "scene-backgrounds"
                      : k === "country"
                        ? "scene-countries"
                        : undefined
                  }
                  placeholder={
                    k === "region"
                      ? "Swiss Alps, Lauterbrunnen valley…"
                      : k === "city"
                        ? "Select a city by typing its name"
                        : ""
                  }
                  onChange={(e) => update(i, k, e.target.value)}
                />
              </label>
            ))}
          </div>
          <label>
            Location direction
            <textarea
              value={l.details}
              maxLength={1000}
              placeholder="Time of day, season, weather, visual details…"
              onChange={(e) => update(i, "details", e.target.value)}
            />
          </label>
          {locations.length > 1 && (
            <Button
              type="button"
              variant="ghost"
              onClick={() => setLocations(locations.filter((_, n) => n !== i))}
            >
              Remove location {i + 1}
            </Button>
          )}
        </div>
      ))}
      <Button
        type="button"
        variant="outline"
        disabled={locations.length >= 12}
        onClick={() => setLocations([...locations, emptyLocation()])}
      >
        Add another location
      </Button>
      <p>
        Choose suggestions or type any background, country or city. Shots rotate
        through these locations while retaining the selected cast.
      </p>
      {!hideCast && (
        <>
          <label>
            On-screen cast arrangement
            <select
              name="cast_mode"
              aria-label="On-screen cast arrangement"
              value={mode}
              onChange={(e) => setMode(e.target.value)}
            >
              <option value="scenery">Scenery only — no artists</option>
              <option value="male_solo">Male solo</option>
              <option value="female_solo">Female solo</option>
              <option value="duet">Male & female duet</option>
            </select>
          </label>
          {romantic && mode === "scenery" && (
            <p>
              Romantic context can use a duet.{" "}
              <Button
                type="button"
                variant="outline"
                onClick={() => setMode("duet")}
              >
                Use duet cast suggestion
              </Button>
            </p>
          )}
          <small>
            For a romantic duet, select both artists. For a solo song, select one.
            The musical artist remains independent of the on-screen cast.
          </small>
          <div className="identity-members">
            {["male_solo", "duet"].includes(mode) && (
              <CastSelector role="male" value={values.male_artist} />
            )}{" "}
            {["female_solo", "duet"].includes(mode) && (
              <CastSelector role="female" value={values.female_artist} />
            )}
          </div>
        </>
      )}
    </fieldset>
  );
}
