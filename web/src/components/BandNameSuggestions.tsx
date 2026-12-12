import { useState } from "react";
import { Button } from "./ui";
import { languageName } from "./artistChoices";

type Idea = { name: string; native?: string; cultures?: string[] };
const ideas: Record<string, Idea[]> = {
  te: [
    { name: "Vennela Collective", native: "వెన్నెల" },
    { name: "Swara Tarangalu", native: "స్వర తరంగాలు" },
    { name: "Raaga Velugu", native: "రాగ వెలుగు" },
    { name: "Chiru Gaali", native: "చిరుగాలి" },
    { name: "Naada Vennela", native: "నాద వెన్నెల" },
    { name: "Svara Seven", native: "స్వర" },
    { name: "Godavari Groove", cultures: ["andhra", "godavari", "ఆంధ్ర"] },
    {
      name: "Deccan Dhwani",
      native: "దక్కన్ ధ్వని",
      cultures: ["telangana", "deccan", "hyderabad", "తెలంగాణ"],
    },
    { name: "Vennela Roots", cultures: ["folk", "జానపద"] },
    { name: "Raaga Canvas", cultures: ["classical", "carnatic", "శాస్త్రీయ"] },
  ],
  ta: [
    { name: "Isai Alai", native: "இசை அலை" },
    { name: "Nila Collective", native: "நிலா" },
    { name: "Pudhu Osai", native: "புது ஓசை" },
    { name: "Thendral Notes", native: "தென்றல்" },
    { name: "Vaanam Voices", native: "வானம்" },
    { name: "Isai Vattam", native: "இசை வட்டம்" },
    { name: "Marina Melodies", cultures: ["chennai", "marina", "சென்னை"] },
    { name: "Madurai Echoes", cultures: ["madurai", "மதுரை"] },
    { name: "Mann Osai", native: "மண் ஓசை", cultures: ["folk", "நாட்டுப்புற"] },
    { name: "Raaga Vaanam", cultures: ["classical", "carnatic"] },
  ],
  kn: [
    { name: "Naada Taranga", native: "ನಾದ ತರಂಗ" },
    { name: "Belaku Collective", native: "ಬೆಳಕು" },
    { name: "Hosa Swara", native: "ಹೊಸ ಸ್ವರ" },
    { name: "Gaali Notes", native: "ಗಾಳಿ" },
    { name: "Raaga Belaku", native: "ರಾಗ ಬೆಳಕು" },
    { name: "Swara Payana", native: "ಸ್ವರ ಪಯಣ" },
    { name: "Mysuru Melodies", cultures: ["mysuru", "mysore", "ಮೈಸೂರು"] },
    {
      name: "Karavali Cadence",
      cultures: ["karavali", "coastal", "mangaluru", "ಕರಾವಳಿ"],
    },
    { name: "Naada Roots", cultures: ["folk", "ಜನಪದ"] },
    { name: "Raaga Mantapa", cultures: ["classical", "carnatic"] },
  ],
  ml: [
    { name: "Naada Nilaavu", native: "നാദ നിലാവ്" },
    { name: "Mazha Collective", native: "മഴ" },
    { name: "Puthiya Thaalam", native: "പുതിയ താളം" },
    { name: "Kaattu Notes", native: "കാറ്റ്" },
    { name: "Raaga Mazha", native: "രാഗ മഴ" },
    { name: "Nilaavu Voices", native: "നിലാവ്" },
    { name: "Malabar Melodies", cultures: ["malabar", "മലബാർ"] },
    { name: "Kochi Cadence", cultures: ["kochi", "cochin", "കൊച്ചി"] },
    {
      name: "Manninte Thaalam",
      native: "മണ്ണിന്റെ താളം",
      cultures: ["folk", "നാടൻ"],
    },
    { name: "Naada Canvas", cultures: ["classical", "carnatic"] },
  ],
  hi: [
    { name: "Sur Safar", native: "सुर सफ़र" },
    { name: "Nayi Dhun", native: "नई धुन" },
    { name: "Raag Rang", native: "राग रंग" },
    { name: "Chaand Collective", native: "चाँद" },
    { name: "Dhun Dastaan", native: "धुन दास्तान" },
    { name: "Awaaz Circle", native: "आवाज़" },
    {
      name: "Dilli Dhun",
      native: "दिल्ली धुन",
      cultures: ["delhi", "dilli", "दिल्ली"],
    },
    {
      name: "Awadh Awaaz",
      native: "अवध आवाज़",
      cultures: ["lucknow", "awadh", "लखनऊ", "अवध"],
    },
    {
      name: "Mitti Ke Sur",
      native: "मिट्टी के सुर",
      cultures: ["folk", "लोक"],
    },
    {
      name: "Raag Aangan",
      native: "राग आँगन",
      cultures: ["classical", "hindustani", "शास्त्रीय"],
    },
  ],
  en: [
    { name: "Velvet Horizon" },
    { name: "The Lantern Collective" },
    { name: "Silver Current" },
    { name: "Echo & Ember" },
    { name: "Midnight Orchard" },
    { name: "The Open Chord" },
    { name: "Coastal Frequencies", cultures: ["coastal", "coast", "ocean"] },
    { name: "City Afterglow", cultures: ["urban", "city", "modern"] },
    { name: "Cedar & Strings", cultures: ["folk", "acoustic", "roots"] },
    { name: "The Velvet Ensemble", cultures: ["classical", "orchestra"] },
  ],
};
function shuffled<T>(values: T[]) {
  const result = [...values];
  for (let i = result.length - 1; i > 0; i--) {
    const j = Math.floor(Math.random() * (i + 1));
    [result[i], result[j]] = [result[j], result[i]];
  }
  return result;
}

export function bandNameIdeas(
  language: string,
  culture: string,
  instructions = "",
): Idea[] {
  const label = languageName(language);
  const context = culture.trim().split(/[,/]/)[0].slice(0, 30);
  const influence = /soul|soulful/i.test(instructions)
    ? "Soul"
    : /folk|acoustic|roots/i.test(instructions)
      ? "Roots"
      : /rock|energetic/i.test(instructions)
        ? "Electric"
        : /melody|romantic|love/i.test(instructions)
          ? "Serenade"
          : "Sound";
  const pool: Idea[] = ideas[language] || [
    { name: `${label} Afterglow` },
    { name: `${label} Echoes` },
    { name: `${label} ${influence} Collective` },
    { name: `${label} Horizon` },
    { name: `${label} Current` },
    { name: `${label} Soundwaves` },
    { name: `${label} Lanterns` },
    { name: `${label} Reverie` },
    { name: `${context || label} ${influence} Sessions` },
    { name: `${context || label} Rhythm Circle` },
  ];
  const terms = `${culture} ${instructions}`.toLocaleLowerCase();
  const matched = shuffled(
    pool.filter((idea) => idea.cultures?.some((term) => terms.includes(term))),
  );
  const rest = shuffled(pool.filter((idea) => !matched.includes(idea)));
  return shuffled([
    ...matched.slice(0, 3),
    ...rest.slice(0, 6 - Math.min(matched.length, 3)),
  ]);
}

export function BandNameSuggestions({
  language,
  culture,
  instructions,
  onChoose,
}: {
  language: string;
  culture: string;
  instructions: string;
  onChoose: (name: string) => void;
}) {
  const [names, setNames] = useState(() =>
    bandNameIdeas(language, culture, instructions),
  );
  return (
    <section
      className="band-name-suggestions"
      aria-label="Band name suggestions"
    >
      <div className="band-name-heading">
        <strong>{languageName(language)} band name ideas</strong>
        <Button
          type="button"
          variant="ghost"
          onClick={() =>
            setNames((previous) => {
              const next = bandNameIdeas(language, culture, instructions);
              return JSON.stringify(next) === JSON.stringify(previous)
                ? next.reverse()
                : next;
            })
          }
        >
          More ideas
        </Button>
      </div>
      <p>
        Fresh ideas for your language and culture. Use creative instructions for
        musical influences, then ask for more ideas. Choose a name or keep your
        own; check name availability before releasing.
      </p>
      <div className="band-name-grid">
        {names.map((idea) => (
          <button
            type="button"
            className="band-name-option"
            key={idea.name}
            onClick={() => onChoose(idea.name)}
          >
            <strong>{idea.name}</strong>
            {idea.native && <span lang={language}>{idea.native}</span>}
          </button>
        ))}
      </div>
    </section>
  );
}
