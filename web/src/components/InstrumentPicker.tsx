import { useState } from "react";
import { X } from "lucide-react";
import { Button } from "./ui";

export const GENDER_OPTIONS = [
  { value: "unspecified", label: "Unspecified" },
  { value: "female", label: "Female" },
  { value: "male", label: "Male" },
  { value: "non_binary", label: "Non-binary" },
] as const;

export const PERFORMANCE_MODE_OPTIONS = [
  { value: "vocal", label: "Vocal" },
  { value: "instrumental", label: "Instrumental" },
  { value: "both", label: "Vocal & Instrumental" },
  { value: "character", label: "Character / On-screen Artist" },
] as const;

export const OUTFIT_STYLE_OPTIONS = [
  { value: "auto", label: "Auto (varied modern)" },
  { value: "modern", label: "Modern" },
  { value: "concert", label: "Concert" },
  { value: "traditional", label: "Traditional" },
  { value: "casual", label: "Casual" },
  { value: "jam_session", label: "Jam session" },
  { value: "festive", label: "Festive / Grand" },
] as const;

export const AVAILABLE_INSTRUMENTS = [
  "Acoustic Guitar",
  "Electric Guitar",
  "Bass Guitar",
  "Piano",
  "Keyboard / Synth",
  "Violin",
  "Cello",
  "Harp",
  "Flute / Bansuri",
  "Veena",
  "Sitar",
  "Sarod",
  "Santoor",
  "Tabla",
  "Mridangam",
  "Ghatam",
  "Dholak",
  "Harmonium",
  "Nadaswaram",
  "Shehnai",
  "Drums",
  "Percussion",
  "Saxophone",
  "Trumpet",
  "Clarinet",
  "Mandolin",
  "Ukulele",
  "Accordion",
  "Banjo",
] as const;

export function InstrumentPicker({
  value,
  onChange,
  disabled = false,
}: {
  value: string[];
  onChange: (next: string[]) => void;
  disabled?: boolean;
}) {
  const [selectedOption, setSelectedOption] = useState("");
  const [custom, setCustom] = useState("");

  const addInstrument = (raw: string) => {
    const cleaned = raw.trim();
    if (!cleaned || value.length >= 30) return;
    if (value.some((item) => item.toLowerCase() === cleaned.toLowerCase())) {
      return;
    }
    onChange([...value, cleaned]);
  };

  const removeInstrument = (item: string) => {
    onChange(value.filter((v) => v !== item));
  };

  const remaining = AVAILABLE_INSTRUMENTS.filter(
    (inst) => !value.some((v) => v.toLowerCase() === inst.toLowerCase()),
  );

  return (
    <div style={{ display: "grid", gap: "0.5rem" }}>
      <label>
        Instruments (select from list)
        <select
          aria-label="Add instrument from list"
          value={selectedOption}
          disabled={disabled || value.length >= 30}
          onChange={(e) => {
            const picked = e.target.value;
            if (picked) {
              addInstrument(picked);
              setSelectedOption("");
            }
          }}
        >
          <option value="">Choose an instrument to add…</option>
          {remaining.map((inst) => (
            <option key={inst} value={inst}>
              {inst}
            </option>
          ))}
        </select>
      </label>
      {!disabled && (
        <div style={{ display: "flex", gap: "0.5rem", alignItems: "center" }}>
          <input
            aria-label="Custom instrument"
            value={custom}
            onChange={(e) => setCustom(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter") {
                e.preventDefault();
                addInstrument(custom);
                setCustom("");
              }
            }}
            maxLength={80}
            placeholder="Or type a custom instrument…"
          />
          <Button
            type="button"
            variant="outline"
            disabled={!custom.trim() || value.length >= 30}
            onClick={() => {
              addInstrument(custom);
              setCustom("");
            }}
          >
            Add
          </Button>
        </div>
      )}
      {value.length > 0 ? (
        <div
          style={{
            display: "flex",
            flexWrap: "wrap",
            gap: "0.4rem",
            marginTop: "0.15rem",
          }}
        >
          {value.map((inst) => (
            <span
              key={inst}
              className="badge"
              style={{
                display: "inline-flex",
                alignItems: "center",
                gap: "0.35rem",
              }}
            >
              {inst}
              {!disabled && (
                <button
                  type="button"
                  aria-label={`Remove ${inst}`}
                  onClick={() => removeInstrument(inst)}
                  style={{
                    border: "none",
                    background: "transparent",
                    padding: 0,
                    cursor: "pointer",
                    display: "inline-flex",
                    color: "inherit",
                  }}
                >
                  <X size={13} />
                </button>
              )}
            </span>
          ))}
        </div>
      ) : (
        <small className="muted">No instruments selected yet.</small>
      )}
    </div>
  );
}

