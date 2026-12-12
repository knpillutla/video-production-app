"""Automatic clothing, environment (indoor vs outdoor), and lighting resolver
based on production format, dance/movement style, musical genre, mood, and theme."""

from __future__ import annotations


LIGHTING_PRESETS: dict[str, str] = {
    "natural_daylight": "clean, crisp natural outdoor daylight photography with balanced true-to-life white balance, clear blue/bright sky colors, flattering natural skin tones, and natural depth of field (no orange or sepia haze)",
    "warm_golden_hour": "warm golden-hour sunset backlighting with luminous amber hair rim light, soft volumetric sunbeams, rich golden warmth, and creamy shallow-depth-of-field bokeh",
    "indoor_warm_festive": "rich warm indoor chandelier, fairy-light, and brass-diya festive glow with flattering warm skin tones and sparkling bokeh",
    "indoor_neon_club": "cinematic indoor night club lighting with crisp front key light on faces, vibrant magenta-cyan-amber neon rim highlights, and atmospheric haze",
    "concert_spotlights": "dramatic sweeping volumetric concert spotlights and vibrant stage backlighting with crisp balanced front key light on performers",
    "moody_twilight": "intimate moody blue-hour twilight and warm low-key evening lamp lighting with soft rim highlights and creamy bokeh",
    "sunrise_mist": "radiant volumetric golden sunrise sunbeams piercing soft morning mist with crisp pastel dawn sky and luminous clarity",
}


DEITY_WORLDS: dict[str, list[dict[str, str]]] = {
    "shiva": [
        {
            "setting_type": "cosmic_mountain",
            "environment": "vast snow-crowned Mount Kailash summit beneath a deep sapphire Milky Way galaxy, luminous crescent moon, swirling silver glacial mist, and crystalline Lake Manasarovar far below",
            "lighting": "ethereal silver-blue moonlight and radiant violet-indigo cosmic nebula glow with crisp icy rim highlights",
            "spiritual_energy": "ascetic cosmic stillness fused with primordial Shiva Tandava power — deep sapphire, glacial silver, vibhuti ash-white, and astral violet palette",
        },
        {
            "setting_type": "cosmic_space",
            "environment": "infinite deep-space cosmic nebula swirling with stardust, glowing indigo-and-cyan galactic rings, floating crystalline mountain fragments, and a radiant golden-white Damaru aura",
            "lighting": "dramatic cosmic starlight and glowing cyan-violet celestial rim lighting with luminous astral depth",
            "spiritual_energy": "boundless universal dissolution and cosmic rebirth — deep space indigo, celestial cyan, and electric silver-gold energy",
        },
        {
            "setting_type": "himalayan_river",
            "environment": "misty high-altitude Himalayan valley where the turquoise sacred Ganga river rushes past ancient mossy boulders, pine silhouettes, and drifting rudraksha-scented mountain clouds at twilight",
            "lighting": "cool twilight sapphire sky contrasted with warm glowing sacred fire embers and silver-blue water reflections",
            "spiritual_energy": "raw untamed Himalayan serenity and fierce inner detachment — deep pine emerald, glacial turquoise, and ember-gold accents",
        },
    ],
    "durga": [
        {
            "setting_type": "celestial_mountain_fire",
            "environment": "dramatic high crimson-and-gold mountain ridge above billowing saffron storm clouds at blazing sunrise, surrounded by blooming scarlet hibiscus, glowing sacred flames, and a majestic golden lion resting peacefully nearby",
            "lighting": "blazing crimson-vermilion and molten-gold solar backlighting with powerful volumetric rays piercing dramatic clouds",
            "spiritual_energy": "fierce protective Shakti power, fearless triumph over darkness, and maternal radiance — blazing vermilion, royal crimson, molten gold, and saffron fire palette",
        },
        {
            "setting_type": "heavenly_lotus_sky",
            "environment": "vast heavenly crimson-and-amber cloud realm floating above sunlit peaks, with a monumental glowing golden-red lotus dais, swirling divine fire embers, and cascading rose petals across the open sky",
            "lighting": "radiant warm scarlet-gold celestial aura with dramatic twilight-indigo horizon depth",
            "spiritual_energy": "invincible cosmic mother energy (Adi Parashakti) — luminous ruby red, burnished gold, and deep twilight majesty",
        },
    ],
    "sai": [
        {
            "setting_type": "outdoor_asan_gathering",
            "environment": "peaceful sunlit open-air Shirdi village courtyard beneath a grand ancient neem tree, where Baba sits humbly on a simple stone asan beside a softly glowing earthen dhuni fire, with serene modest devotees seated respectfully on the earth in the warm softly-blurred background",
            "lighting": "warm gentle golden morning sunlight filtering softly through neem leaves with comforting earthy amber dhuni glow",
            "spiritual_energy": "humble earthy compassion, universal love (Sabka Malik Ek), and grounded healing peace — warm ochre, ivory white, neem-leaf green, and soft dawn gold palette",
        },
        {
            "setting_type": "outdoor_veranda_twilight",
            "environment": "humble open-air weathered sandstone veranda (Dwarkamai courtyard) opening to a vast serene twilight sky, glowing sacred dhuni fire pit, clay lamps, drifting sandalwood incense, and peaceful open countryside beyond",
            "lighting": "warm amber dhuni firelight and soft clay-lamp glow contrasted against a calm indigo-violet evening sky",
            "spiritual_energy": "deep comforting refuge, quiet wisdom, and soulful evening peace — warm sandstone ochre, amber firelight, and tranquil twilight indigo",
        },
        {
            "setting_type": "celestial_dawn_meadow",
            "environment": "serene open golden-dawn earth meadow surrounded by gentle misty hills, blooming white jasmine and marigold bushes, a simple rustic stone seat, and luminous sunbeams descending from a peaceful pastel sky",
            "lighting": "pure soft sunrise golden rays piercing gentle morning mist with serene heartwarming clarity",
            "spiritual_energy": "boundless grace, simplicity, and uplifting spiritual reassurance — ivory, soft saffron, misty gold, and pastel sky-blue palette",
        },
    ],
    "vishnu": [
        {
            "setting_type": "heavenly_vaikuntha",
            "environment": "ethereal heavenly Vaikuntha realm floating high above luminous pearl-white and sapphire clouds over the infinite cosmic Milky Ocean (Kshira Sagara), framed by blooming celestial pink lotuses and subtle golden Sudarshana radiance",
            "lighting": "sovereign celestial pearl-and-gold radiance against a deep azure-sapphire heavenly expanse with crystalline clarity",
            "spiritual_energy": "sovereign cosmic preservation, serene majesty, and timeless Vaikuntha bliss — royal sapphire, pearl white, lotus pink, and imperial gold palette",
        },
        {
            "setting_type": "cosmic_ocean",
            "environment": "vast tranquil starlit cosmic ocean stretching to an endless glowing horizon of nebulae and golden cloudbanks, with shimmering bioluminescent lotus ripples and radiant heavenly sunbeams",
            "lighting": "luminous golden-azure celestial light reflecting gently across endless serene cosmic waters",
            "spiritual_energy": "infinite protective calm and universal harmony — deep oceanic blue, celestial gold, and serene pearl luminescence",
        },
    ],
    "ganesha": [
        {
            "setting_type": "sacred_garden_grove",
            "environment": "joyful sunlit lush sacred garden grove beside a sparkling crystal stream, overflowing with blooming red hibiscus, golden marigolds, swaying banana leaves, lush emerald foliage, and drifting flower petals under a bright morning sky",
            "lighting": "crisp joyous golden morning sunlight with warm sparkling water reflections and vibrant auspicious clarity",
            "spiritual_energy": "joyful auspicious beginnings, obstacle-removing warmth, and celebratory wisdom — vibrant vermilion, saffron orange, fresh emerald green, and bright sunlit gold palette",
        },
        {
            "setting_type": "celestial_lotus_terrace",
            "environment": "spacious open-air sandstone riverside terrace overlooking a sunlit lotus pond and misty green hills at dawn, adorned with fresh marigold garlands, glowing brass lamps, and blooming pink lotuses",
            "lighting": "radiant warm saffron-gold dawn sunbeams illuminating misty emerald hills and shimmering water",
            "spiritual_energy": "welcoming festive abundance, intellect, and benevolent protection — auspicious vermilion, sunlit gold, rose-lotus, and lush nature greens",
        },
    ],
    "krishna": [
        {
            "setting_type": "moonlit_vrindavan_river",
            "environment": "enchanting moonlit Vrindavan kadamba forest beside the tranquil shimmering silver-blue Yamuna River, glowing lotus petals drifting on calm water, fireflies dancing among flowering vines, and luminous peacocks in the misty distance",
            "lighting": "dreamy silver-blue full-moonlight with warm golden floating-diya reflections and ethereal forest mist",
            "spiritual_energy": "enchanting divine love (Prema Bhakti), playful flute-like serenity, and poetic wonder — iridescent peacock teal, moonlight silver, deep midnight blue, and warm flute-gold palette",
        },
        {
            "setting_type": "golden_meadow_grove",
            "environment": "lush sunlit Vrindavan blossom grove by a gentle curving river at golden sunset, blooming jasmine and kadamba trees, drifting yellow-and-pink petals, and peaceful sunlit meadows stretching to the horizon",
            "lighting": "luminous golden-hour backlighting with soft pastel rose-and-amber sky and dreamy bokeh",
            "spiritual_energy": "joyful heart-melting devotion and timeless pastoral bliss — peacock emerald, sunlit amber, soft rose, and sky-azure palette",
        },
    ],
    "hanuman": [
        {
            "setting_type": "himalayan_sunrise_peak",
            "environment": "towering dramatic golden Himalayan mountain summit rising high above an endless sunlit sea of clouds, with blazing saffron dawn rays piercing the sky, wind-swept prayer banners, and majestic snow peaks on the horizon",
            "lighting": "blazing heroic golden-saffron sunrise backlighting with intense radiant solar beams and crisp epic clarity",
            "spiritual_energy": "unstoppable heroic devotion, fearless strength, and blazing solar vitality — blazing sindoor orange, molten gold, sunlit cloud-white, and crisp sky-blue palette",
        },
        {
            "setting_type": "celestial_sky_clouds",
            "environment": "vast high-altitude celestial sky above roaring sunlit cumulus clouds and distant Himalayan valleys, glowing with radiant golden-orange sunrise energy and wind-swept stardust",
            "lighting": "dramatic high-energy golden solar halo and vibrant saffron-amber rim lighting",
            "spiritual_energy": "boundless courage, Vayu-putra wind power, and triumphant spiritual energy — fiery saffron, radiant gold, and vast sky-blue power",
        },
    ],
    "rama": [
        {
            "setting_type": "sacred_forest_river",
            "environment": "noble serene Chitrakoot riverside forest hermitage beside the tranquil flowing Sarayu river at crisp golden dawn, surrounded by blossoming ashoka trees, misty sunlit hills, and drifting lotus petals on clear water",
            "lighting": "pure crisp golden morning sunlight with balanced natural clarity, gentle river mist, and luminous warm serenity",
            "spiritual_energy": "noble dharmic grace, calm royal righteousness, and serene compassion — pure dawn gold, forest emerald, ivory, and clear sky-blue palette",
        },
    ],
    "lakshmi": [
        {
            "setting_type": "celestial_lotus_waterfall",
            "environment": "luminous heavenly lotus lake at golden sunrise with cascading crystal waterfalls, hundreds of glowing pink and white lotuses floating on golden-mirrored water, and radiant sunbeams drifting through fragrant mist",
            "lighting": "radiant warm rose-gold and pearl sunrise glow with shimmering water reflections and abundant luminous sparkle",
            "spiritual_energy": "serene spiritual abundance, grace, purity, and radiant prosperity — rose-gold, lotus pink, pearl ivory, and warm sunlit gold palette",
        },
    ],
    "saraswati": [
        {
            "setting_type": "misty_pearl_lake",
            "environment": "ethereal mist-kissed high mountain lake at serene pearl-white dawn, crystal-clear reflective water covered with blooming white lotuses, graceful white swans gliding gently, and snow-dusted peaks under a pastel sky",
            "lighting": "pure luminous pearl-white and pale-sky-blue dawn radiance with soft crystalline highlights",
            "spiritual_energy": "pure serene wisdom, musical harmony (Nada Brahma), and tranquil creative clarity — pure ivory white, crystalline silver, soft sky-blue, and gentle pale-gold palette",
        },
    ],
    "murugan": [
        {
            "setting_type": "emerald_hilltop_clouds",
            "environment": "sunlit emerald-green misty Western Ghats hilltop sanctuary overlooking rolling valleys and luminous morning clouds, framed by lush tropical hills, gentle sunrise mist, and vibrant peacock-blue accents",
            "lighting": "crisp radiant golden sunrise shafts piercing emerald-green mountain mist with vibrant luminous clarity",
            "spiritual_energy": "youthful radiant valor, clarity, and joyful spiritual victory — vibrant peacock blue, sunlit gold, emerald green, and warm crimson accents",
        },
    ],
    "jesus": [
        {
            "setting_type": "galilee_dawn_olive_grove",
            "environment": "serene sunlit ancient Galilean hillside olive grove overlooking the tranquil shimmering Sea of Galilee at golden dawn, gentle morning mist, wild lilies and stone paths, and vast heavenly rays breaking through soft clouds",
            "lighting": "radiant warm heavenly golden-dawn sunbeams piercing soft morning clouds with serene Renaissance-inspired clarity",
            "spiritual_energy": "boundless unconditional love, gentle healing grace, and heavenly peace — warm ivory, olive green, sky azure, and luminous gold palette",
        },
        {
            "setting_type": "celestial_heavenly_light",
            "environment": "luminous open celestial sky above vast sunlit clouds and peaceful golden mountains, bathed in radiant sunbeams and gentle drifting doves in peaceful majesty",
            "lighting": "ethereal warm white-gold heavenly light with serene sky-blue atmospheric depth",
            "spiritual_energy": "redemptive hope, compassionate peace, and divine light — pure radiant white, sky blue, and warm amber gold",
        },
    ],
    "islamic_spiritual": [
        {
            "setting_type": "madinah_starlit_courtyard",
            "environment": "breathtaking luminous twilight desert horizon and serene Arabian date-palm oasis overlooking tranquil golden dunes beneath a radiant crescent moon and starry indigo sky, illuminated by warm glowing brass Moroccan/Arabian lanterns and a pure beam of heavenly golden light (Nur) — strictly symbolic and architectural/natural with NO human depiction of the Prophet",
            "lighting": "ethereal emerald-indigo starlit twilight balanced with warm glowing golden lantern light and a radiant beam of celestial light",
            "spiritual_energy": "profound reverence, serenity, mercy (Rahmah), and pure divine light (Nur) — deep emerald, midnight sapphire, warm desert gold, and luminous pearl palette",
        },
        {
            "setting_type": "mount_hira_golden_dawn",
            "environment": "majestic tranquil desert mountain summit bathed in golden sunrise mist overlooking sweeping valleys and luminous dawn clouds, with subtle glowing lantern arches and peaceful drifting desert breeze — purely symbolic, majestic nature and sacred light with NO human depiction of the Prophet",
            "lighting": "radiant golden-amber dawn sunlight piercing serene mountain mist with awe-inspiring clarity",
            "spiritual_energy": "spiritual reflection, guidance, and timeless peace (Salam) — burnished gold, warm desert ochre, emerald twilight, and pure dawn light",
        },
    ],
    "buddha": [
        {
            "setting_type": "bodhi_tree_lotus_dawn",
            "environment": "tranquil ancient Bodhi tree sanctuary beside a mirror-still misty lotus pond at peaceful pastel sunrise, blooming white and pink lotuses, gentle golden morning mist, and serene distant mountains",
            "lighting": "soft meditative pastel-gold sunrise glow with calm reflective water highlights",
            "spiritual_energy": "deep mindful stillness, boundless compassion (Karuna), and serene awakening — soft saffron, lotus ivory, misty jade, and tranquil gold",
        },
    ],
}


DEVOTIONAL_ENVIRONMENTS: list[dict[str, str]] = [
    {
        "setting_type": "cosmic_space",
        "environment": "vast awe-inspiring cosmic nebula sanctuary suspended among glowing golden-indigo galaxies, luminous stardust streams, and an infinite starlit horizon",
        "lighting": "ethereal celestial starlight and radiant golden-indigo cosmic aura with spacious depth",
        "spiritual_energy": "boundless universal transcendence — deep cosmic indigo, radiant stardust gold, and luminous sapphire",
    },
    {
        "setting_type": "heavenly_clouds",
        "environment": "luminous heavenly cloud realm floating high above pastel saffron-and-rose cumulus clouds, golden sunbeams, and drifting jasmine petals in an infinite open sky",
        "lighting": "radiant saffron-gold dawn sunbeams illuminating ethereal clouds with heavenly warm glow",
        "spiritual_energy": "uplifting heavenly bliss and serene celestial peace — pastel saffron, rose-gold, pearl white, and open sky azure",
    },
    {
        "setting_type": "himalayan_dawn",
        "environment": "serene uncluttered Himalayan mountain plateau at peaceful golden dawn overlooking misty snow peaks, gentle floating clouds, and blooming alpine wildflowers",
        "lighting": "soft warm golden sunrise light piercing crisp mountain mist with majestic spacious depth",
        "spiritual_energy": "elevated meditative stillness and sacred earth majesty — golden dawn amber, snow white, and crisp sky blue",
    },
    {
        "setting_type": "river_ghat",
        "environment": "tranquil moonlit sacred riverbank with natural carved stone steps, hundreds of glowing floating leaf diyas drifting on gentle water ripples, and misty mountains in the distance",
        "lighting": "luminous warm diya reflections dancing on twilight blue-gold river water with soft glowing mist",
        "spiritual_energy": "flowing devotional serenity and healing water peace — twilight sapphire, shimmering gold, and soft silver mist",
    },
    {
        "setting_type": "sacred_grove",
        "environment": "peaceful open-air ancient sacred neem and banyan grove draped with fresh jasmine and marigold garlands, natural mossy stones, glowing earthen lamps, and gentle fireflies under twilight foliage",
        "lighting": "enchanting warm golden lantern light under emerald-indigo dusk foliage with soft glowing bokeh",
        "spiritual_energy": "grounded nature harmony and heartfelt earthy devotion — lush emerald, warm amber lantern light, and twilight indigo",
    },
    {
        "setting_type": "waterfall_sanctuary",
        "environment": "misty sacred mountain valley with cascading turquoise waterfalls, crystal-clear lotus pond, blooming pink and white lotuses, and lush sunlit cliffs",
        "lighting": "crisp luminous morning sunbeams creating subtle golden-rainbow mist prisms and serene radiant highlights",
        "spiritual_energy": "pure revitalizing nature energy and joyful spiritual renewal — turquoise water, lotus pink, emerald cliffs, and sunlit gold",
    },
    {
        "setting_type": "outdoor_devotee_courtyard",
        "environment": "serene sunlit open-air earth courtyard under a sprawling banyan tree beside a glowing sacred dhuni, with humble peaceful devotees seated calmly in the softly-blurred distance",
        "lighting": "warm natural morning sunlight filtering through tree canopy with gentle golden-ochre warmth",
        "spiritual_energy": "living community devotion, humility, and compassionate grace — earthy ochre, sunlit ivory, and warm natural greens",
    },
]


def _match_deity_key(deity_text: str) -> str:
    low = (deity_text or "").strip().lower()
    if not low:
        return ""
    # Check primary deity (first in comma-separated list) first, then full string
    primary = low.split(",")[0].strip()
    patterns: list[tuple[str, tuple[str, ...]]] = [
        ("sai", ("sai", "shirdi", "sainath", "baba")),
        ("shiva", ("shiva", "siva", "mahadev", "shankar", "rudra", "nataraja", "bholenath", "lingam", "neelakantha")),
        ("durga", ("durga", "kali", "shakti", "parvati", "amba", "chamundi", "bhavani", "lalita", "tripura", "devi", "mata", "ammavaru", "kanaka durga")),
        ("ganesha", ("ganesh", "ganesha", "vinayaka", "ganapati", "vigneshwara", "lambodara", "gajanana")),
        ("vishnu", ("vishnu", "venkateswara", "venkateshwara", "balaji", "narayana", "hari", "govinda", "srinivasa", "padmanabha", "narasimha")),
        ("krishna", ("krishna", "radha", "gopala", "madhava", "keshava", "muralidhara", "kanha")),
        ("hanuman", ("hanuman", "anjaneya", "maruti", "bajrang", "pavanputra", "veer hanuman")),
        ("rama", ("rama", "ram", "sita", "raghava", "ayodhya", "kodandarama")),
        ("lakshmi", ("lakshmi", "mahalakshmi", "padmavathi", "ashta lakshmi")),
        ("saraswati", ("saraswati", "saraswathi", "sharada", "vagdevi")),
        ("murugan", ("murugan", "kartikeya", "karthikeya", "subrahmanya", "subramanya", "shanmukha", "skanda", "vel")),
        ("jesus", ("jesus", "christ", "yeshua", "messiah", "virgin mary", "mother mary")),
        ("islamic_spiritual", ("muhammad", "mohammed", "mohammad", "allah", "islam", "quran", "prophet", "madinah", "mecca", "sufi")),
        ("buddha", ("buddha", "gautama", "siddhartha", "bodhisattva")),
    ]
    for scope in (primary, low):
        for key, tokens in patterns:
            if any(tok in scope for tok in tokens):
                return key
    return ""


def _pick_bhajan_satsang_env(seed: str, deity_name: str = "") -> dict[str, str]:
    import hashlib

    deity_key = _match_deity_key(deity_name)
    satsang_pools: dict[str, list[dict[str, str]]] = {
        "sai": [
            {
                "setting_type": "bhajan_satsang_neem_twilight",
                "environment": "peaceful twilight open-air Shirdi earth courtyard beneath a sprawling ancient neem tree (Dwarkamai courtyard), where Shri Shirdi Sai Baba sits humbly on a simple stone asan beside a softly glowing earthen dhuni fire, surrounded in an immersive semi-circle by modestly dressed devotees seated cross-legged on woven mats (seen mostly from behind and 3/4 side in warm foreground depth, some gently holding brass manjira cymbals, tabla, and harmonium) singing bhajan together by warm clay diyas",
                "lighting": "warm golden dhuni firelight and glowing earthen oil lamps contrasted against a serene twilight indigo-amber sky filtering softly through neem leaves",
                "spiritual_energy": "deeply immersive communal Satsang devotion, humble compassion, and heart-melting peace — warm earthy ochre, ivory, glowing diya amber, and peaceful twilight indigo",
            },
            {
                "setting_type": "bhajan_satsang_morning_banyan",
                "environment": "serene sunlit morning open-air village earth clearing under a grand banyan tree with blooming jasmine and marigold bushes, where Shri Shirdi Sai Baba sits calmly on a rustic stone asan while modestly dressed devotees sit cross-legged in a warm semi-circle around him (viewed mostly from behind and 3/4 side in foreground depth) singing soulful morning bhajan with harmonium, dholak, and gentle hand-clapping",
                "lighting": "pure volumetric golden morning sunbeams piercing through banyan foliage with soft uplifting mist and crisp natural warmth",
                "spiritual_energy": "pure comforting dawn grace, humility, and joyful morning satsang serenity — warm dawn gold, ivory, fresh leaf green, and pastel sky",
            },
            {
                "setting_type": "bhajan_satsang_starlit_river",
                "environment": "tranquil starlit open-air Godavari riverbank stone terrace at night, where Shri Shirdi Sai Baba sits peacefully on a simple woven asan near glowing brass oil lamps and a sacred dhuni, surrounded in an immersive semi-circle by modestly dressed devotees seated cross-legged (seen mostly from behind and 3/4 side) singing meditative evening bhajan as hundreds of tiny leaf diyas float across the calm river behind them",
                "lighting": "luminous warm diya and dhuni reflections dancing on deep indigo river water beneath a clear starlit sky",
                "spiritual_energy": "deep soulful evening surrender and boundless spiritual refuge — midnight sapphire, amber firelight, and serene silver-gold",
            },
        ],
        "krishna": [
            {
                "setting_type": "bhajan_satsang_vrindavan_moon",
                "environment": "enchanting moonlit Vrindavan kadamba riverside grove beside the shimmering silver-blue Yamuna River, where Lord Krishna is gracefully seated on a floral-draped stone dais surrounded in an immersive semi-circle by modestly dressed devotees seated cross-legged (seen mostly from behind and 3/4 side in soft foreground depth) singing soulful kirtan with harmonium, mridanga, and kartals amidst glowing floating leaf diyas",
                "lighting": "dreamy silver-blue full-moonlight blended with warm golden diya reflections on calm river water and ethereal forest mist",
                "spiritual_energy": "immersive Prema Bhakti kirtan bliss and poetic wonder — peacock teal, moonlight silver, lotus pink, and warm golden diya glow",
            },
            {
                "setting_type": "bhajan_satsang_vrindavan_sunset",
                "environment": "lush golden-hour Vrindavan blossom meadow overlooking a peaceful curving river and blooming lotus pond, where Lord Krishna sits serenely beneath flowering kadamba trees surrounded in an immersive semi-circle by modestly dressed devotees seated cross-legged (seen mostly from behind and 3/4 side) singing joyous devotional bhajan with flute, harmonium, and rhythmic kartals",
                "lighting": "radiant warm rose-and-amber sunset backlighting with drifting golden petals and creamy serene depth",
                "spiritual_energy": "heart-melting joyous devotional love and timeless pastoral serenity — sunlit amber, peacock emerald, soft rose, and sky gold",
            },
        ],
        "shiva": [
            {
                "setting_type": "bhajan_satsang_himalaya_twilight",
                "environment": "serene high-altitude Himalayan twilight clearing beside the glowing sacred Ganga under a starry sapphire sky and misty snow peaks, with Lord Shiva seated majestically on a natural mountain stone asan beside a sacred glowing dhuni fire, surrounded in an immersive semi-circle by modestly dressed peaceful devotees and sadhus seated cross-legged (seen mostly from behind and 3/4 side in warm foreground depth) singing meditative Shiva bhajan with damaru, tanpura, and brass lamps",
                "lighting": "ethereal silver-blue Himalayan twilight and starry sky contrasted with warm glowing sacred firelight illuminating the gathering",
                "spiritual_energy": "profound meditative stillness rising into ecstatic Shiva bhakti — deep cosmic sapphire, glacial silver, and warm sacred firelight",
            },
            {
                "setting_type": "bhajan_satsang_kailash_dawn",
                "environment": "vast misty Himalayan mountain plateau at crisp golden dawn overlooking serene turquoise alpine waters and distant snow-crowned peaks, where Lord Shiva sits in tranquil majesty on a natural stone dais surrounded in an immersive semi-circle by modestly dressed devotees seated cross-legged (seen mostly from behind and 3/4 side) singing resonant Shiva bhajan with tanpura, bells, and glowing lamps",
                "lighting": "crisp luminous golden-pink Himalayan dawn light piercing gentle glacial mist",
                "spiritual_energy": "elevated mountain transcendence and pure peaceful devotion — snow white, dawn rose-gold, and glacial turquoise",
            },
        ],
        "durga": [
            {
                "setting_type": "bhajan_satsang_shakti_dusk",
                "environment": "luminous open-air twilight hilltop courtyard overlooking dramatic crimson-gold dusk clouds, with Goddess Durga seated radiantly on a lotus-and-silk asan surrounded in an immersive semi-circle by modestly dressed devotees seated cross-legged (seen mostly from behind and 3/4 side in foreground depth) singing devotional Devi bhajan with glowing brass oil lamps, red hibiscus garlands, dholak, and cymbals",
                "lighting": "radiant warm vermilion-and-gold lamp glow against a majestic crimson-indigo twilight sky",
                "spiritual_energy": "heart-stirring protective Shakti bhakti and communal reverence — luminous vermilion, molten gold, and serene evening indigo",
            },
            {
                "setting_type": "bhajan_satsang_shakti_sunrise",
                "environment": "grand sunlit mountain-ridge blossom terrace above rolling saffron morning clouds, with Goddess Durga seated gracefully on a blooming scarlet-lotus asan surrounded in an immersive semi-circle by modestly dressed devotees seated cross-legged (seen mostly from behind and 3/4 side) singing uplifting Devi bhajan with glowing ceremonial lamps and drifting rose petals",
                "lighting": "blazing golden-crimson sunrise rays illuminating soft saffron clouds with heroic warmth",
                "spiritual_energy": "radiant fearless devotion and maternal warmth — saffron gold, scarlet lotus, and luminous dawn clarity",
            },
        ],
        "ganesha": [
            {
                "setting_type": "bhajan_satsang_garden_dusk",
                "environment": "joyful lantern-lit open-air sacred garden courtyard beside a tranquil lotus stream draped with fresh marigold and red hibiscus garlands, where Lord Ganesha sits benevolently on a floral asan surrounded in an immersive semi-circle by modestly dressed devotees and families seated cross-legged (seen mostly from behind and 3/4 side in foreground depth) singing festive bhajan with harmonium, tabla, and glowing brass diyas",
                "lighting": "warm festive golden lantern and diya light beneath a soft twilight sky with luminous floral reflections",
                "spiritual_energy": "joyful auspicious Satsang warmth, unity, and obstacle-removing grace — saffron gold, vermilion, lush emerald, and warm candlelight",
            },
            {
                "setting_type": "bhajan_satsang_morning_lotus",
                "environment": "bright sunlit open-air riverside lotus terrace overlooking misty emerald hills at golden morning, where Lord Ganesha sits peacefully on a marigold-adorned stone asan surrounded in an immersive semi-circle by modestly dressed devotees seated cross-legged (seen mostly from behind and 3/4 side) singing melodious morning bhajan with mridangam, manjira, and warm incense",
                "lighting": "crisp joyous golden morning sunlight with sparkling water reflections and vibrant auspicious clarity",
                "spiritual_energy": "welcoming festive morning energy and benevolent wisdom — sunlit gold, vermilion, lotus pink, and fresh emerald",
            },
        ],
        "vishnu": [
            {
                "setting_type": "bhajan_satsang_riverghat",
                "environment": "grand tranquil open-air twilight riverbank courtyard overlooking calm lotus-strewn waters and a glowing celestial horizon, with Lord Vishnu / Venkateswara seated serenely on an ornate lotus asan surrounded in an immersive semi-circle by modestly dressed devotees seated cross-legged (seen mostly from behind and 3/4 side in foreground depth) singing soulful bhajan with veena, mridangam, and hundreds of glowing brass lamps",
                "lighting": "sovereign warm golden oil-lamp radiance contrasted with serene twilight sapphire-and-pearl sky reflections",
                "spiritual_energy": "majestic soothing Vaikuntha devotion and communal harmony — royal sapphire, pearl ivory, lotus pink, and warm golden glow",
            },
            {
                "setting_type": "bhajan_satsang_celestial_terrace",
                "environment": "luminous open-air white-marble hilltop terrace above pastel dawn clouds overlooking misty green valleys, with Lord Vishnu / Venkateswara seated in serene majesty on a golden lotus dais surrounded in an immersive semi-circle by modestly dressed devotees seated cross-legged (seen mostly from behind and 3/4 side) singing meditative bhajan with tanpura, flute, and glowing brass lamps",
                "lighting": "pure pearl-and-gold dawn sunbeams illuminating ethereal clouds and warm lamp highlights",
                "spiritual_energy": "serene heavenly peace and timeless devotional majesty — pearl white, royal azure, and soft dawn gold",
            },
        ],
    }
    pool = satsang_pools.get(deity_key)
    if pool:
        eff_seed = f"bhajan:{seed}:{deity_key}"
        idx = int(hashlib.sha256(eff_seed.encode("utf-8")).hexdigest()[:8], 16) % len(pool)
        return pool[idx]
    base = _pick_devotional_env(f"bhajan:{seed}", deity_name)
    return {
        "setting_type": f"bhajan_satsang_{base['setting_type']}",
        "environment": (
            f"{base['environment']}, arranged as an intimate immersive open-air Satsang gathering where the deity sits serenely on a simple sacred asan "
            "surrounded in a warm semi-circle by modestly dressed devotees seated cross-legged on woven mats (seen mostly from behind and 3/4 side in soft foreground depth, "
            "with harmonium, tabla, brass manjira cymbals, and glowing earthen diyas) singing bhajan together"
        ),
        "lighting": base["lighting"],
        "spiritual_energy": base.get("spiritual_energy", "") + " — warm immersive communal Satsang devotion",
    }


def _pick_devotional_env(seed: str, deity_name: str = "") -> dict[str, str]:
    import hashlib

    deity_key = _match_deity_key(deity_name)
    pool = DEITY_WORLDS.get(deity_key) or DEVOTIONAL_ENVIRONMENTS
    eff_seed = f"{seed}:{deity_key}" if (seed or deity_key) else ""
    if not eff_seed:
        return pool[0]
    idx = int(hashlib.sha256(eff_seed.encode("utf-8")).hexdigest()[:8], 16) % len(pool)
    return pool[idx]


def resolve_visual_direction(
    *,
    production_format: str = "",
    dance_style: str = "",
    genre: str = "",
    mood: str = "",
    theme: str = "",
    culture: str = "",
    custom_theme: str = "",
    lighting_style: str = "auto",
    seed: str = "",
    deity_name: str = "",
) -> dict[str, str]:
    res = _resolve_visual_direction_inner(
        production_format=production_format,
        dance_style=dance_style,
        genre=genre,
        mood=mood,
        theme=theme,
        culture=culture,
        custom_theme=custom_theme,
        seed=seed,
        deity_name=deity_name,
    )
    ls = (lighting_style or "auto").strip().lower()
    if ls != "auto" and ls in LIGHTING_PRESETS:
        res = {**res, "lighting": LIGHTING_PRESETS[ls], "lighting_override": ls}
    return res


def _resolve_visual_direction_inner(
    *,
    production_format: str = "",
    dance_style: str = "",
    genre: str = "",
    mood: str = "",
    theme: str = "",
    culture: str = "",
    custom_theme: str = "",
    seed: str = "",
    deity_name: str = "",
) -> dict[str, str]:
    """Return cohesive clothing, setting (indoor/outdoor), and lighting direction."""
    pf = (production_format or "").strip().lower()
    ds = (dance_style or "").strip().lower()
    gn = (genre or "").strip().lower()
    md = (mood or "").strip().lower()
    th = (theme or "").strip().lower()
    ct = (custom_theme or "").strip().lower()
    blob = " ".join([pf, ds, gn, md, th, ct])

    def has_any(*tokens: str) -> bool:
        return any(t in blob for t in tokens)

    # 1. Live Jam Session
    if pf == "jam_session" or has_any("studio jam", "jam session", "unplugged"):
        return {
            "category": "jam_session",
            "setting_type": "indoor",
            "environment": "warm intimate indoor acoustic recording studio with wooden acoustic paneling, vintage condenser microphones, acoustic guitars, keyboards, percussion, and glowing Edison bulbs",
            "lighting": "warm cozy indoor tungsten studio key lighting with soft amber rim light, natural skin tones, and intimate shallow-depth-of-field bokeh",
            "female_wardrobe": "wearing relaxed stylish smart-casual studio musician attire (soft knit or linen overshirt with tasteful modern accessories and natural loose hair)",
            "male_wardrobe": "wearing relaxed smart-casual studio musician attire (textured linen or flannel shirt with rolled sleeves, dark denim, and classic wristwatch)",
            "neutral_wardrobe": "wearing relaxed smart-casual studio musician attire with textured fabrics and subtle accessories",
        }

    # 2. Live Concert / Arena Stage
    if pf == "concert" or md == "concert" or has_any("concert", "stadium", "arena rock"):
        return {
            "category": "concert",
            "setting_type": "indoor_or_night_stage",
            "environment": "grand live concert stage with towering illuminated truss lighting rigs, glowing LED stage backdrop, atmospheric concert haze, stage monitors, and cheering audience silhouettes in bokeh",
            "lighting": "dramatic sweeping volumetric concert spotlights and vibrant colorful stage backlighting with crisp balanced front key light on the performers",
            "female_wardrobe": "wearing a glamorous stage-ready performance outfit with subtle metallic shimmer, expressive styling, and confident concert presence",
            "male_wardrobe": "wearing a sharp charismatic stage-ready performance jacket over a sleek fitted shirt with tailored dark trousers",
            "neutral_wardrobe": "wearing bold charismatic stage-ready concert performance attire with subtle metallic accents",
        }

    # 2a. High-Energetic Song with Catchy Viral Hook Step
    if has_any("hook step"):
        return {
            "category": "hook_step_energetic",
            "setting_type": "dynamic_stage_or_outdoor",
            "environment": "vibrant high-energy music-video set with colorful architectural backdrops, kinetic stage lighting rigs, sunlit festive plaza or neon-lit performance avenue, and spacious open dance floor",
            "lighting": "crisp high-energy music-video lighting with bold warm golden key light, colorful cyan and amber cinematic rim lights, and vibrant punchy contrast",
            "female_wardrobe": "wearing a vibrant stylish high-energy dance outfit (colorful trendy flared skirt with chic fitted top, Indo-western co-ord, or sleek modern dance dress with fluid movement, cute hair clip, necklace, bangles, and anklets)",
            "male_wardrobe": "wearing a vibrant stylish high-energy dance outfit (bold color-blocked jacket or stylish textured overshirt over a fitted tee, tailored joggers/denim, and clean sneakers)",
            "neutral_wardrobe": "wearing a vibrant trendy high-energy music-video dance outfit with bold color accents",
        }

    # 2b. Telugu / South Indian Item Song (high-energy cinema mass special dance)
    if has_any("item song", "special dance"):
        return {
            "category": "telugu_item_song",
            "setting_type": "indoor_night_set",
            "environment": "grand high-budget Tollywood cinema dance set with ornate illuminated arches, sparkling golden light curtains, glowing colorful festive lanterns, reflective dance floor, and cinematic stage haze",
            "lighting": "vibrant high-energy Tollywood cinema dance-set lighting with warm golden spotlights, dramatic magenta and amber rim lights, glittering bokeh, and crisp flattering key light on the performers",
            "female_wardrobe": "wearing a glamorous tasteful Tollywood cinema dance costume (shimmering embroidered sequined lehenga-choli or glittering Indo-western dance outfit with full-coverage modest silhouette, statement jhumkas, stacked shimmering bangles, and flowing wavy hair)",
            "male_wardrobe": "wearing a bold charismatic Tollywood mass-hero dance outfit (vibrant embroidered or metallic-accented jacket over a stylish dark shirt with rolled sleeves, fitted dark trousers, and classic watch)",
            "neutral_wardrobe": "wearing a glamorous high-energy Tollywood cinema dance costume with shimmering jewel-toned embroidery",
        }

    # 3. Bollywood / Sangeet / Wedding Celebration
    if has_any("sangeet", "wedding", "mehndi", "baraat") or (
        th == "celebration" and has_any("bollywood", "indian", "telugu", "tamil", "hindi", "punjabi")
    ):
        return {
            "category": "sangeet_celebration",
            "setting_type": "indoor",
            "environment": "grand indoor palace banquet hall and festive sangeet dance floor adorned with cascading marigold and jasmine garlands, glittering chandeliers, fairy-light curtains, and glowing brass diyas",
            "lighting": "rich warm indoor chandelier and fairy-light golden glow with vibrant jewel-toned festive uplighting, flattering warm skin tones, and sparkling bokeh",
            "female_wardrobe": "wearing a richly embroidered festive jewel-toned lehenga choli or flowing anarkali with sheer sequined dupatta, traditional jhumka earrings, stacked bangles, and floral-accented waves",
            "male_wardrobe": "wearing a tailored festive embroidered bandhgala or silk kurta with richly textured Nehru jacket, pocket square, and classic wristwatch",
            "neutral_wardrobe": "wearing richly embroidered festive Indian celebration attire in jewel tones with warm traditional accents",
        }

    # 4. Garba / Dandiya Raas
    if has_any("garba", "dandiya"):
        return {
            "category": "garba_festive",
            "setting_type": "outdoor_night",
            "environment": "grand festive open-air night courtyard draped with thousands of glowing string lights, vibrant colorful textile canopies, and hanging traditional lanterns",
            "lighting": "radiant warm night-festival string-light and lantern illumination with colorful ambient reflections and lively cinematic clarity",
            "female_wardrobe": "wearing a vibrant traditional mirror-work chaniya choli with flowing colorful embroidered dupatta, oxidized silver bangles, and festive hair accents",
            "male_wardrobe": "wearing a vibrant traditional embroidered kediyu or festive kurta with colorful patterned stole and tailored churidar",
            "neutral_wardrobe": "wearing vibrant traditional mirror-work festive folk attire in rich celebratory colors",
        }

    # 5. Classical Indian (Bharatanatyam, Kuchipudi, Kathak, Odissi, Carnatic, Ghazal, Sufi)
    if has_any(
        "bharatanatyam",
        "kuchipudi",
        "kathak",
        "odissi",
        "mohiniyattam",
        "carnatic",
        "hindustani",
        "ghazal",
        "sufi",
        "qawwali",
        "classical",
    ):
        return {
            "category": "classical_heritage",
            "setting_type": "indoor",
            "environment": "illuminated carved stone heritage temple mandapam or grand classical performance hall adorned with glowing brass oil lamps, carved pillars, and fresh jasmine garlands",
            "lighting": "warm sculptural golden brass-lamp glow and dramatic soft theatrical key lighting with rich heritage architectural depth",
            "female_wardrobe": "wearing an authentic rich temple-border silk classical dance saree or embroidered silk anarkali, fresh jasmine flowers in braided hair, traditional gold jewelry, and delicate ghungroo ankle bells",
            "male_wardrobe": "wearing a dignified rich silk classical kurta and traditional dhoti with woven gold-border angavastram",
            "neutral_wardrobe": "wearing dignified traditional handloom silk classical attire with warm gold-border accents",
        }

    # 6. Party / Club / EDM / Hip-Hop / Street / Breakdance / K-Pop
    if has_any(
        "party",
        "club",
        "edm",
        "electronic",
        "synth-pop",
        "hip-hop",
        "rap",
        "trap",
        "breakdance",
        "popping",
        "locking",
        "street dance",
        "k-pop",
        "j-pop",
        "afrobeats",
        "dancehall",
    ):
        return {
            "category": "party_urban_club",
            "setting_type": "indoor_night",
            "environment": "stylish upscale indoor nightclub dance floor or sleek neon-lit urban night lounge with glossy reflective floors, atmospheric light beams, and vibrant modern architecture",
            "lighting": "cinematic indoor night club lighting with crisp warm-white key light on faces, moody magenta-cyan-amber neon rim highlights, and dynamic volumetric haze",
            "female_wardrobe": "wearing chic modern party / stylish contemporary streetwear (sleek shimmering pleated skirt with stylish top, evening dress, or coordinated jacket with modern necklace, earrings, hair accessory, and bracelets)",
            "male_wardrobe": "wearing sharp modern night-out / stylish streetwear (sleek dark bomber or tailored evening jacket over a crisp fitted tee, slim trousers, and clean sneakers or dress shoes)",
            "neutral_wardrobe": "wearing stylish contemporary urban night-out attire with clean modern silhouettes",
        }

    # 7. Rock / Indie Rock / Alternative
    if has_any("rock", "alternative", "metal", "punk"):
        return {
            "category": "rock_live",
            "setting_type": "indoor",
            "environment": "atmospheric brick-walled indoor live music loft or moody industrial studio stage with vintage guitar amplifiers, glowing tungsten bulbs, and subtle haze",
            "lighting": "high-contrast cinematic indoor stage backlighting with moody warm-amber rim light and crisp dramatic shadows",
            "female_wardrobe": "wearing stylish rock-chic attire (tailored dark denim or leather-accented jacket over a graphic or ribbed top with layered silver accessories)",
            "male_wardrobe": "wearing classic rock-chic attire (textured dark jacket over a fitted charcoal tee, slim dark jeans, and boots)",
            "neutral_wardrobe": "wearing stylish dark textured indie-rock attire with subtle metallic hardware",
        }

    # 8. Jazz / Blues / Lounge / R&B / Soul / Lo-fi
    if has_any("jazz", "blues", "lounge", "r&b", "neo-soul", "soul", "lo-fi", "ambient"):
        return {
            "category": "lounge_moody",
            "setting_type": "indoor_evening",
            "environment": "plush dimly lit velvet indoor jazz lounge or cozy rain-streaked evening loft with warm glowing table lamps, soft bokeh city lights through tall windows, and vintage wood textures",
            "lighting": "intimate low-key indoor evening lighting with warm golden lamp glow, soft blue-hour window rim light, and creamy shallow-depth bokeh",
            "female_wardrobe": "wearing sophisticated modest evening lounge attire (flowing satin or velvet midi dress with delicate gold jewelry and soft curls)",
            "male_wardrobe": "wearing sophisticated tailored evening lounge attire (crisp dark button-down or turtleneck under a soft structured blazer with classic watch)",
            "neutral_wardrobe": "wearing refined evening lounge attire in rich muted tones",
        }

    # 9. Devotional / Spiritual (unique deity-specific sacred world, palette & spiritual energy)
    if (
        pf == "spiritual_bhajan"
        or th in {"spiritual_devotional", "spiritual_mantra"}
        or md == "devotional"
        or bool((deity_name or "").strip())
        or has_any("devotional", "bhajan", "keerthana", "spiritual", "mantra")
    ):
        dev_env = (
            _pick_bhajan_satsang_env(seed, deity_name or custom_theme)
            if pf == "spiritual_bhajan"
            else _pick_devotional_env(seed, deity_name or custom_theme)
        )
        return {
            "category": "devotional",
            "setting_type": dev_env["setting_type"],
            "environment": dev_env["environment"],
            "lighting": dev_env["lighting"],
            "spiritual_energy": dev_env.get("spiritual_energy", ""),
            "female_wardrobe": "wearing a strictly modest full-coverage traditional silk saree with full sleeves and draped pallu covering shoulders, chest, and legs down to the ankles in serene ivory, soft saffron, or pastel gold with fresh jasmine flowers",
            "male_wardrobe": "wearing a strictly modest full-coverage full-sleeve traditional ivory or soft saffron silk kurta/kafni robe covering chest, arms, and legs down to the ankles with neatly draped angavastram",
            "neutral_wardrobe": "wearing strictly modest full-coverage traditional sacred attire covering shoulders, chest, arms, and legs down to the ankles in serene ivory and warm gold tones (never revealing bare skin)",
        }

    # 10. Bhangra / Folk / Mass Beats / Teenmaar / Kuthu / Lavani / Bihu
    if md in {"mass_beats", "folk", "folk_dance", "energetic"} or has_any(
        "bhangra", "giddha", "punjabi", "folk", "mass", "teenmaar", "kuthu", "dappu", "lavani", "bihu"
    ):
        return {
            "category": "folk_mass_festive",
            "setting_type": "outdoor_festive",
            "environment": "vibrant sunlit festive outdoor courtyard, colorful heritage festival street, or golden countryside celebration draped with vibrant bunting and warm lanterns",
            "lighting": "crisp bright golden outdoor sunlight or vibrant festive dusk lantern light with rich saturated colors and energetic cinematic clarity",
            "female_wardrobe": "wearing vibrant colorful regional festive attire (bright embroidered half-saree, patiala salwar with phulkari dupatta, or colorful contemporary ethnic-fusion outfit with lively bangles)",
            "male_wardrobe": "wearing vibrant stylish regional festive/mass attire (bright textured shirt or embroidered festive kurta with rolled sleeves, stylish waistcoat or jacket, and tailored trousers)",
            "neutral_wardrobe": "wearing vibrant colorful festive regional attire with lively celebratory accents",
        }

    # 11. Salsa / Ballroom / Waltz / Tango / Latin / Flamenco
    if has_any("salsa", "bachata", "latin", "reggaeton", "ballroom", "waltz", "tango", "flamenco"):
        return {
            "category": "ballroom_latin",
            "setting_type": "indoor_evening",
            "environment": "warm grand evening ballroom with glowing crystal chandeliers or a romantic twilight cobblestone plaza strung with warm golden bistro lights",
            "lighting": "warm romantic evening chandelier and bistro-light glow with golden rim highlights and cinematic depth",
            "female_wardrobe": "wearing a graceful flowing evening dance dress with fluid skirt movement, delicate jewelry, and softly styled hair",
            "male_wardrobe": "wearing a sharp fitted evening button-down shirt (or sleek vest/blazer) with tailored dark trousers and dress shoes",
            "neutral_wardrobe": "wearing elegant tailored evening dance attire with fluid movement",
        }

    # 12. Default: Romantic / Melody / Nature / Acoustic Ballad (outdoor golden-hour)
    return {
        "category": "romantic_outdoor",
        "setting_type": "outdoor",
        "environment": "scenic sunlit outdoor gardens, grand heritage stone arches, or tranquil golden-hour lakeside promenade with blooming flowers",
        "lighting": "clean, crisp natural daylight photography with balanced true-to-life white balance, clear natural colors, flattering natural skin tones, and natural depth of field (no heavy orange or sepia haze)",
        "female_wardrobe": "",
        "male_wardrobe": "",
        "neutral_wardrobe": "",
    }
