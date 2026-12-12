import { useId, useState } from "react";

export type Choice = { value: string; label: string; search?: string };
export function SearchableChoice({
  label,
  name,
  value,
  options,
  onChange,
  required = false,
  placeholder,
  custom = false,
}: {
  label: string;
  name: string;
  value: string;
  options: Choice[];
  onChange: (value: string) => void;
  required?: boolean;
  placeholder?: string;
  custom?: boolean;
}) {
  const id = useId();
  const selected = options.find((option) => option.value === value);
  const [query, setQuery] = useState<string | null>(null);
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(0);
  const text = query ?? selected?.label ?? value;
  const normalize = (value: string) =>
    value.trim().toLocaleLowerCase().normalize("NFKD").replace(/\p{M}/gu, "");
  const normalized = normalize(query || "");
  const exactName = (option: Choice) =>
    normalize(option.label.split(" · ")[0].split(" (")[0]);
  const matches = options
    .filter(
      (option) =>
        !normalized ||
        normalize(
          `${option.label} ${option.value} ${option.search || ""}`,
        ).includes(normalized),
    )
    .sort((a, b) => {
      const score = (option: Choice) =>
        normalize(option.value) === normalized ||
        exactName(option) === normalized
          ? 0
          : exactName(option).startsWith(normalized)
            ? 1
            : 2;
      return score(a) - score(b) || a.value.length - b.value.length;
    });
  const shown = matches.slice(0, 30);
  function choose(option: Choice) {
    onChange(option.value);
    setQuery(null);
    setOpen(false);
    setActive(0);
  }
  return (
    <div className="searchable-choice">
      <label htmlFor={id}>{label}</label>
      <input
        id={id}
        role="combobox"
        aria-autocomplete="list"
        aria-expanded={open}
        aria-controls={id + "-list"}
        aria-activedescendant={
          open && shown[active] ? id + "-option-" + active : undefined
        }
        autoComplete="off"
        value={text}
        required={required}
        placeholder={placeholder}
        onFocus={(e) => {
          setOpen(true);
          setQuery(null);
          setActive(0);
          e.currentTarget.select();
        }}
        onChange={(e) => {
          setQuery(e.target.value);
          setOpen(true);
          setActive(0);
          onChange(e.target.value);
        }}
        onBlur={() => {
          setOpen(false);
          const exact = options.find(
            (option) =>
              option.label.toLocaleLowerCase() ===
                text.trim().toLocaleLowerCase() ||
              option.value.toLocaleLowerCase() ===
                text.trim().toLocaleLowerCase() ||
              exactName(option) === normalize(text),
          );
          if (exact) choose(exact);
          else {
            onChange(text.trim());
            setQuery(null);
          }
        }}
        onKeyDown={(e) => {
          if (e.key === "ArrowDown") {
            e.preventDefault();
            setOpen(true);
            setActive((i) => Math.min(i + 1, shown.length - 1));
          }
          if (e.key === "ArrowUp") {
            e.preventDefault();
            setActive((i) => Math.max(0, i - 1));
          }
          if (e.key === "Escape" && open) {
            e.preventDefault();
            e.stopPropagation();
            setOpen(false);
            setQuery(null);
          }
          if (e.key === "Enter" && open) {
            e.preventDefault();
            if (shown[active]) choose(shown[active]);
            else {
              onChange(text.trim());
              setQuery(null);
              setOpen(false);
            }
          }
        }}
      />
      <input type="hidden" name={name} value={value} />
      {open && (
        <div
          className="choice-options"
          id={id + "-list"}
          role="listbox"
          aria-label={label + " options"}
        >
          {shown.map((option, index) => (
            <button
              type="button"
              role="option"
              aria-selected={active === index}
              id={id + "-option-" + index}
              key={option.value}
              tabIndex={-1}
              onMouseDown={(e) => e.preventDefault()}
              onClick={() => choose(option)}
            >
              {option.label}
            </button>
          ))}
          {matches.length > 30 && (
            <small>
              Keep typing to narrow {matches.length.toLocaleString()} matches.
            </small>
          )}
          {!shown.length && (
            <small>
              {custom
                ? "Use your own value by leaving this field."
                : "Choose a language name or enter a language tag, e.g. es-419."}
            </small>
          )}
        </div>
      )}
    </div>
  );
}
