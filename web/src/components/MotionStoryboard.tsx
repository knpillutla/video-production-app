import { useEffect, useState } from "react";
import { useStudio } from "../api";
import { Button, ErrorNotice } from "./ui";
export type StoryShot = {
  position: number;
  start_seconds: number;
  duration_seconds: number;
  generation_seconds: number;
  location: {
    background: string;
    country: string;
    city: string;
    region: string;
  };
  camera: string;
  motion_prompt: string;
};
export type MotionDetails = {
  provider?: { platform: string; model: string };
  prompts?: string[];
  base_microusd?: number;
  reserve_microusd?: number;
  generated_seconds?: number;
  replacement_allowance_percent?: number;
  approved?: boolean;
  note?: string;
};
export function ScenePreview({
  videoId,
  position = 0,
  clip = false,
}: {
  videoId: string;
  position?: number;
  clip?: boolean;
}) {
  const workspace = useStudio((s) => s.workspace);
  const [url, setUrl] = useState("");
  const [error, setError] = useState<unknown>();
  useEffect(() => {
    let alive = true;
    let object = "";
    setError(undefined);
    fetch(
      `/api/v1/song-videos/${videoId}/media?${clip ? "clip" : "image"}=${position}`,
      { headers: { "X-Workspace-ID": workspace } },
    )
      .then(async (r) => {
        if (!r.ok)
          throw new Error("This artifact is not ready or is unavailable");
        return r.blob();
      })
      .then((blob) => {
        object = URL.createObjectURL(blob);
        if (alive) setUrl(object);
        else URL.revokeObjectURL(object);
      })
      .catch((e) => {
        if (alive) setError(e);
      });
    return () => {
      alive = false;
      if (object) URL.revokeObjectURL(object);
      setUrl("");
    };
  }, [workspace, videoId, position, clip]);
  return (
    <>
      <ErrorNotice error={error} />
      {url &&
        (clip ? (
          <video
            src={url}
            controls
            style={{ width: "100%", maxHeight: "32rem" }}
          />
        ) : (
          <img
            src={url}
            alt={`Storyboard shot ${position + 1}`}
            style={{ width: "100%", maxHeight: "32rem", objectFit: "contain" }}
          />
        ))}
    </>
  );
}
export function MotionStoryboard({
  id,
  status,
  timeline,
  motion,
  imageCount,
  clipCount,
  clipPositions = [],
  allowance = 20,
  pending,
  onChange,
}: {
  id: string;
  status: string;
  timeline: StoryShot[];
  motion: MotionDetails;
  imageCount: number;
  clipCount: number;
  clipPositions?: number[];
  allowance?: number;
  pending: boolean;
  onChange: (path: string, body: unknown) => void;
}) {
  const [selected, setSelected] = useState(0);
  const [showClip, setShowClip] = useState(false);
  const [prompts, setPrompts] = useState(
    motion.prompts || timeline.map((s) => s.motion_prompt),
  );
  const [allowanceValue, setAllowanceValue] = useState(
    motion.replacement_allowance_percent ?? allowance,
  );
  const dirty =
    !!motion.provider &&
    (JSON.stringify(prompts) !== JSON.stringify(motion.prompts) ||
      allowanceValue !== motion.replacement_allowance_percent);
  const shot = timeline[selected];
  const money = (n = 0) =>
    new Intl.NumberFormat("en-US", {
      style: "currency",
      currency: "USD",
    }).format(n / 1e6);
  if (!shot) return null;
  return (
    <section>
      <h4>Storyboard & motion review</h4>
      <p>
        Each generated clip is 5 seconds. Up to four fal clips run in flight at
        once.
      </p>
      <p>
        {timeline.length} shots · {imageCount} storyboard images · {clipCount}{" "}
        motion clips saved. Review faces, wardrobe, locations and shot direction
        before approving motion.
      </p>
      <label>
        Storyboard shot
        <select
          aria-label="Storyboard shot"
          value={selected}
          onChange={(e) => {
            setSelected(Number(e.target.value));
            setShowClip(false);
          }}
        >
          {timeline.map((s, i) => (
            <option key={s.position} value={i}>
              Shot {i + 1} · {s.start_seconds.toFixed(2)}s ·{" "}
              {s.location.background}
            </option>
          ))}
        </select>
      </label>
      <p>
        {shot.start_seconds.toFixed(2)}–
        {(shot.start_seconds + shot.duration_seconds).toFixed(2)} seconds ·{" "}
        {shot.generation_seconds}s generated ·{" "}
        {[shot.location.country, shot.location.region, shot.location.city]
          .filter(Boolean)
          .join(" · ")}
      </p>
      {selected < imageCount && (
        <ScenePreview videoId={id} position={selected} clip={showClip} />
      )}{" "}
      {clipPositions.includes(selected) && (
        <Button
          type="button"
          variant="outline"
          onClick={() => setShowClip(!showClip)}
        >
          {showClip ? "Show storyboard image" : "Preview this motion clip"}
        </Button>
      )}
      <p>{shot.camera}</p>
      {status === "storyboard_review" && !motion.approved ? (
        <>
          <form
            onSubmit={(e) => {
              e.preventDefault();
              const f = new FormData(e.currentTarget);
              onChange(`/song-videos/${id}/motion-plan`, {
                prompts,
                replacement_allowance_percent: Number(f.get("allowance")),
              });
            }}
          >
            <label>
              Motion direction for selected shot
              <textarea
                aria-label="Motion direction for selected shot"
                value={prompts[selected]}
                minLength={5}
                maxLength={2200}
                required
                rows={4}
                onChange={(e) =>
                  setPrompts(
                    prompts.map((p, i) =>
                      i === selected ? e.target.value : p,
                    ),
                  )
                }
              />
            </label>
            <label>
              Replacement take allowance (%)
              <input
                name="allowance"
                type="number"
                min={0}
                max={50}
                required
                value={allowanceValue}
                onChange={(e) => setAllowanceValue(Number(e.target.value))}
              />
            </label>
            <Button disabled={pending}>Quote reviewed motion shots</Button>
          </form>
          {motion.provider && (
            <>
              <p>
                {motion.provider.platform} · {motion.provider.model} ·{" "}
                {motion.generated_seconds}s generated
              </p>
              <p>
                First-pass motion: {money(motion.base_microusd)} ·{" "}
                <strong>
                  Motion reserve including allowance:{" "}
                  {money(motion.reserve_microusd)}
                </strong>
              </p>
              <p>{motion.note}</p>
              <details>
                <summary>Review saved motion prompts</summary>
                {motion.prompts?.map((p, i) => (
                  <p key={i}>
                    Shot {i + 1}: {p}
                  </p>
                ))}
              </details>
              <form
                onSubmit={(e) => {
                  e.preventDefault();
                  onChange(`/song-videos/${id}/motion-approve`, {
                    acknowledge_paid_operation: true,
                    acknowledge_external_transfer: true,
                    storyboard_and_cast_reviewed: true,
                    rights_reviewed: true,
                  });
                }}
              >
                <label>
                  <input type="checkbox" required />I reviewed every storyboard
                  image, cast identity, wardrobe and the saved motion prompts.
                </label>
                <label>
                  <input type="checkbox" required />I approve the displayed
                  motion reserve and sending these images and references to fal.
                </label>
                <label>
                  <input type="checkbox" required />I reviewed song, character
                  and image usage rights.
                </label>
                {dirty && (
                  <p>
                    Quote the edited directions again before approving motion.
                  </p>
                )}
                <Button disabled={pending || dirty}>
                  Approve motion cost & generate clips
                </Button>
              </form>
            </>
          )}
        </>
      ) : (
        <p>
          {motion.approved
            ? "The approved motion plan is locked. Generated clips are assembled against the approved master audio."
            : "Artwork is being prepared. Motion remains unapproved."}
        </p>
      )}
      {["ready", "failed", "reconciled"].includes(status) &&
        motion.approved && (
          <details>
            <summary>Replace selected motion shot</summary>
            <form
              onSubmit={(e) => {
                e.preventDefault();
                const f = new FormData(e.currentTarget);
                onChange(`/song-videos/${id}/retake`, {
                  position: selected,
                  prompt: prompts[selected],
                  reason: f.get("reason"),
                });
              }}
            >
              <label>
                Replacement motion direction
                <textarea
                  value={prompts[selected]}
                  minLength={5}
                  maxLength={2200}
                  required
                  onChange={(e) =>
                    setPrompts(
                      prompts.map((p, i) =>
                        i === selected ? e.target.value : p,
                      ),
                    )
                  }
                />
              </label>
              <label>
                Reason for replacement
                <textarea
                  name="reason"
                  minLength={5}
                  maxLength={1000}
                  required
                />
              </label>
              <p>
                Creates a new unapproved rendition, reusing other clips and all
                storyboard images. Review the replacement cost before
                generation. The original video stays available.
              </p>
              <Button disabled={pending}>Prepare replacement take</Button>
            </form>
          </details>
        )}
    </section>
  );
}
