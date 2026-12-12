import { useQuery } from "@tanstack/react-query";
import { api } from "../api";
import { ErrorNotice } from "./ui";

export function ComposerStyle({ inherit = false }: { inherit?: boolean }) {
  const options = useQuery({
    queryKey: ["lyrics-options"],
    queryFn: () => api<{ composer_styles: Record<string, { label: string; direction: string }> }>("/lyrics/options"),
  });
  return <>
    <ErrorNotice error={options.error} />
    <label>
      Composer-inspired musical direction
      <select name="composer_style" defaultValue={inherit ? "inherit" : "auto"}>
        {inherit && <option value="inherit">From approved lyrics</option>}
        {Object.entries(options.data?.composer_styles || {auto: {label: "Language-native cinematic", direction: ""}}).map(([key, value]) => <option key={key} value={key}>{value.label} — {value.direction}</option>)}
      </select>
    </label>
    <p>Cinematic lyrics and music for a high-budget film in the selected language, with a hummable hook, expressive vocals and polished production. Composer-inspired options guide the arrangement while the song stays original.</p>
  </>;
}
