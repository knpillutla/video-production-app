import { Check, LockKeyhole } from "lucide-react";
import { PageHeading } from "../components/ui";
const phases = [
  [
    "Foundation",
    "Performer records, PostgreSQL, API, CLI, durable worker queues, local storage, and an Azure SDK adapter.",
  ],
  [
    "Identity & production formats",
    "Approved, immutable identity versions, format registry, Look Bibles, and continuity checks.",
  ],
  [
    "Lyrics & music",
    "Multilingual songwriting, music imports, licensed provider adapters, and audio analysis.",
  ],
  [
    "Production direction",
    "Storyboards, virtual stages, cinematic direction, setlists, and camera coverage.",
  ],
  [
    "Generation & editing",
    "Image and video integrations, lip-sync, recorded footage ingest, proxies, and a timeline editor.",
  ],
  [
    "Finishing & quality",
    "Audio mastering, FFmpeg rendering, 4K exports, and automated quality gates.",
  ],
  [
    "YouTube operations",
    "Authorized OAuth, metadata, thumbnails, release scheduling, publishing approvals, and analytics.",
  ],
  [
    "Production operations",
    "Project permissions, collaboration, rights evidence, spending controls, and recovery.",
  ],
  [
    "Cloud deployment",
    "Azure Container Apps, Helm, Kubernetes, managed identities, and deployment verification.",
  ],
];
export default function Roadmap() {
  return (
    <>
      <PageHeading
        eyebrow="THE BIGGER PICTURE"
        title="Built one solid phase at a time."
        description="A unified production studio, with an honest view of what is available today."
      />
      <div className="notice">
        <LockKeyhole size={20} />
        <div>
          <strong>YouTube operations release</strong>
          <p>
            Lyrics and music generation require private provider configuration,
            a saved budget estimate and paid approval. Local finishing and
            YouTube operations are available. Live YouTube access requires
            Google authorization; production operations and cloud deployment
            remain later phases.
          </p>
        </div>
      </div>
      <div className="roadmap">
        {phases.map(([title, description], i) => (
          <article className="panel roadmap-item" key={title}>
            <span className={i < 7 ? "phase-number current" : "phase-number"}>
              {i < 7 ? <Check size={19} /> : String(i + 1).padStart(2, "0")}
            </span>
            <div>
              <span className="eyebrow">
                PHASE {i + 1} · {i < 7 ? "IMPLEMENTED LOCALLY" : "PLANNED"}
              </span>
              <h2>{title}</h2>
              <p>{description}</p>
            </div>
          </article>
        ))}
      </div>
    </>
  );
}
