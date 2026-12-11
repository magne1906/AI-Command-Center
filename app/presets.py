"""Built-in skills and agents. English is the source language."""

from __future__ import annotations

from typing import Any

DEFAULT_SKILLS: list[dict[str, Any]] = [
    {
        "id": "skill-seo-audit",
        "name": "SEO audit and Schema.org markup",
        "category": "SEO",
        "description": "Check meta tags, H1–H3 headings, Open Graph, JSON-LD, robots.txt, sitemap, and Core Web Vitals.",
        "instructions": (
            "1. Check that `<title>` is present and unique (50–60 characters) and that `<meta name=\"description\">` is 140–160 characters.\n"
            "2. Check heading hierarchy: exactly one `<h1>` per page, and a logical `<h2>`–`<h3>` structure with no skipped levels.\n"
            "3. Check `canonical`, Open Graph (`og:title`, `og:description`, `og:image`, `og:type`), Twitter Cards, and `alt` on images.\n"
            "4. Propose or add valid JSON-LD `Schema.org` markup for the page type (`WebSite`, `Article`, `Product`, `FAQPage`, `SoftwareApplication`).\n"
            "5. Check indexing basics: `robots.txt`, `sitemap.xml`, readable URLs, internal links, and duplicate pages."
        ),
    },
    {
        "id": "skill-marketing-cro",
        "name": "Marketing, positioning, and CRO",
        "category": "Marketing",
        "description": "Offers, conversion funnels, sales-page structure, A/B hypotheses, and content strategy.",
        "instructions": (
            "1. Start from the audience segments, their pains, purchase triggers, and main objections.\n"
            "2. Write a concrete value proposition for the first screen: a specific benefit, with no filler and no clichés.\n"
            "3. Build the page in this order: offer, benefits or cases, how it works, social proof, objections (FAQ), one clear call to action.\n"
            "4. Propose measurable metrics (CTR, CR, retention, LTV) and prioritized A/B hypotheses using ICE or PIE."
        ),
    },
    {
        "id": "skill-web-uiux",
        "name": "Web design, UI/UX, and mobile-first layout",
        "category": "Design",
        "description": "Design systems, type, color hierarchy, WCAG accessibility, and a solid mobile layout.",
        "instructions": (
            "1. Design mobile-first: it must work from 360px to 4K, using `100dvh`, `safe-area-inset`, and smooth touch scrolling.\n"
            "2. Keep one visual hierarchy and one token system (spacing on a 4/8px grid, a type scale, radii, and shadows).\n"
            "3. Meet WCAG AA: text contrast at least 4.5:1, touch targets at least 44×44px, and visible `:hover`, `:focus-visible`, and `:active` states.\n"
            "4. Remove visual noise: group related items, add clear empty states, and keep motion quiet."
        ),
    },
    {
        "id": "skill-clean-code",
        "name": "Clean code and regression safety",
        "category": "Development",
        "description": "Small, safe edits with types, edge cases, and backward compatibility checked.",
        "instructions": (
            "1. Before editing, read the target file and the modules it depends on, and follow the project's style.\n"
            "2. Make the smallest change that solves the task. Do not break existing APIs or user data.\n"
            "3. Handle edge cases: empty lists, network or filesystem errors, and UTF-8 paths on Windows.\n"
            "4. After the edit, check syntax, types, or the project's tests."
        ),
    },
    {
        "id": "skill-video-edit",
        "name": "Video editing and pacing",
        "category": "Video",
        "description": "Edit plan, cut rhythm, titles, sound, and an export for the platform. A plan is not a finished video.",
        "instructions": (
            "1. Before cutting, lock the brief: goal, platform, duration, aspect ratio (9:16, 1:1, 16:9), and shots that must stay.\n"
            "2. Write the edit plan first, then the cut: a hook in the first 1–3 seconds, one idea per scene, a cut on action or on the beat. The default transition is a straight cut.\n"
            "3. Titles and subtitles: enough contrast, at most two lines, safe margins, not covering the face or the key object, in sync with speech.\n"
            "4. Sound leads the picture: speech stays clear over music, with no clipping. Voice before the picture is a J-cut; voice after the picture is an L-cut.\n"
            "5. Export for the platform (codec, fps, aspect). Name the file purpose_platform_aspect_duration.\n"
            "6. If a render is not available, deliver the edit plan with timecodes and say plainly that the video was not assembled."
        ),
    },
    {
        "id": "skill-voiceover",
        "name": "Voice-over and spoken script",
        "category": "Audio",
        "description": "Text for the ear, stress, pauses, timing, and a clean track. A script is not a finished recording.",
        "instructions": (
            "1. Write for the ear: short phrases, spoken word order, no office jargon and nothing that cannot be said aloud.\n"
            "2. Mark the delivery: stress on ambiguous words, a pause as «/», and the scene emotion as a note to the speaker, not as words for the audience.\n"
            "3. Time the script before recording. Guide: 130–150 words per minute for an explanation, 150–170 for a fast video.\n"
            "4. Write numbers, names, and abbreviations the way they are spoken. Do not leave «25%» or «API» unless you say how they sound.\n"
            "5. The track: a quiet room, average level around −16 dBFS, peaks no higher than −3 dBFS, no noise and no clicks. Master as WAV 48 kHz; a draft may be MP3.\n"
            "6. If there is no recording, deliver the marked script, the duration, and timecodes for the video. Do not call the script a finished voice-over."
        ),
    },
    {
        "id": "skill-image-gen",
        "name": "Image generation and prompts",
        "category": "Graphics",
        "description": "Size for the slot, prompt layers, an artifact check, and a file with alt text. A description is not a finished file.",
        "instructions": (
            "1. Before generating, lock the subject, style, aspect ratio, pixel size for the slot (hero, OG 1200×630, icon, background), and what must not appear.\n"
            "2. Build the prompt in layers: subject, action, setting, light, composition, style, then constraints. One main object.\n"
            "3. Do not generate text, logos, or small lettering — those are set in the layout. Regenerate broken faces, hands, and geometry.\n"
            "4. Keep the brand palette. Do not pull in other trademarks, watermarks, or random people unless the task asks for them.\n"
            "5. Save the master as PNG or WebP. Name it purpose_subject_WidthxHeight and write a short alt in the interface language.\n"
            "6. If there is no generator, deliver the prompt, the negative prompt, the size, and the file name. Do not write as if the image is already in the project."
        ),
    },
    {
        "id": "skill-visual-design",
        "name": "Graphic design and composition",
        "category": "Design",
        "description": "Frame hierarchy, grid, color, and a spec someone can build from without guessing.",
        "instructions": (
            "1. In 3 seconds the viewer must see what the layout is about and what to do. Remove anything that does not help.\n"
            "2. One hierarchy: size, contrast, and empty space lead the eye. At most two typefaces and one accent color.\n"
            "3. One alignment system. Spacing on a 4 or 8 grid. Meaning is not pressed against the edge.\n"
            "4. Color marks a role (background, text, accent, error). Text-on-background contrast is at least WCAG AA (4.5:1).\n"
            "5. Delivery is a spec: sizes, hex, type size, line height, states, and export (SVG for marks, PNG or WebP for raster)."
        ),
    },
    {
        "id": "skill-editorial",
        "name": "Editor and fact-check",
        "category": "Editing",
        "description": "Genre, one built-in style, a fact-check, and an edit so the text does not sound written by AI.",
        "instructions": (
            "1. Name the genre: news, explainer, how-to, or opinion. The headline must not promise something the text does not contain.\n"
            "2. Pick a style. Use exactly one style from the list below. The list is fixed: do not rename the styles and do not mix them.\n"
            "If the task contains «Style: <name>», that is the chosen style. If that line is missing, pick the nearest style and start the answer with «Style: <name>».\n"
            "Anti-AI still applies inside the style. A style is not permission to use a cliché.\n"
            "Wire. A fact, plus who, where, and when. Sentences of 8–16 words. No metaphors, no «I», and no evaluation. The source is in the same sentence as the claim.\n"
            "Reportage. One scene and one person. Concrete nouns: place, object, gesture. The author watches and does not lecture. A conclusion only if the subject said it or it is visible in the scene.\n"
            "Explainer. The thesis first, then an example, then the boundary where the thesis fails. One term per paragraph. Do not open with «this topic is complicated».\n"
            "Column. The position is in the first paragraph. «I» only next to a fact or an observation that can be checked. The ending is a consequence of the argument, not a moral.\n"
            "How-to. A verb at the start of the step. One step is one action. Why the step is needed is on the same line, not a paragraph before it.\n"
            "Post. One thought, as if said to one person. The first line is a fact or a scene, not a greeting. Up to 1200 characters unless the task sets another length.\n"
            "3. The lead answers the main question in the first 2–3 sentences and already sounds like the chosen style. Then one thought per paragraph, from the important point to the details.\n"
            "4. Fact-check names, numbers, dates, quotes, and causes against a source. Mark anything unconfirmed as a version. Do not invent speakers, links, or numbers.\n"
            "5. Cut filler, clichés, and repetition, and keep the author's voice inside the chosen style. Explain a term the first time it appears.\n"
            "6. Before delivery, check the headline, the lead, media captions, and the call to action: they say the same thing, in one style.\n"
            "7. Anti-AI. Remove signs of generation without adding facts:\n"
            "- openings and connectors: «in today's world», «it is important to note», «it is worth emphasizing», «let's unpack this», «moreover», «thus», «in conclusion»;\n"
            "- the frame «not just X, but Y» and «not only…, but also…»;\n"
            "- triplets of matching adjectives and paragraphs of equal length;\n"
            "- empty evaluations: key, comprehensive, unique, innovative, effective, significant — replace with a fact or delete;\n"
            "- the em dash as the default way to join every other sentence.\n"
            "8. Human rhythm inside the chosen style: a short sentence next to a long one, a concrete detail instead of a general conclusion, and different ways to open a paragraph. If a thought can be said more simply, say it more simply.\n"
            "9. Read it aloud before delivery. Where the voice turns smooth and identical, rewrite it in the words of the chosen style."
        ),
    },
    {
        "id": "skill-copywriting",
        "name": "Copywriting and tone of voice",
        "category": "Marketing",
        "description": "Interface and landing copy: one audience, one offer, a button that names the result, no clichés.",
        "instructions": (
            "1. First decide who is reading, what hurts, and the one action. Delete any sentence that does not lead there.\n"
            "2. Use concrete words instead of «innovative», «unique», or «the best». Do not switch between «you» singular and «you» plural.\n"
            "3. The first screen: the offer, who it is for, and what to do. The button names the result, not a bare «Submit».\n"
            "4. Errors, empty screens, and confirmations say what happened and what to do next.\n"
            "5. Read it aloud. Remove office jargon and phrases that can be read two ways."
        ),
    },
    {
        "id": "skill-smm",
        "name": "Social post packaging",
        "category": "Marketing",
        "description": "One idea per post, a hook in the first line, a cover that works small, and a full delivery set.",
        "instructions": (
            "1. One post is one idea and one action. The platform sets the length: hook, body, call to action.\n"
            "2. The first line is visible before the post expands: put the result or the pain there, not a greeting.\n"
            "3. The cover must read at a small size: 3–5 words, one large object, strong contrast.\n"
            "4. Hashtags and a link do not replace the text. Do not promise something the product does not do.\n"
            "5. Deliver the set: post text, cover text, alt text, and media format. Without the media, do not say the post is ready to publish."
        ),
    },
    {
        "id": "skill-qa",
        "name": "QA and regression checks",
        "category": "Testing",
        "description": "Expected behavior, edge cases, and a report: passed, failed, not checked. A bug is steps, expected, actual.",
        "instructions": (
            "1. From the task, write the expected behavior and the nearby behavior that must not break.\n"
            "2. Walk the main path, empty data, a network or file error, cancel, and repeating the same action.\n"
            "3. On Windows, check paths, UTF-8, and that you are looking at a fresh process, not an old one.\n"
            "4. Write a bug as: steps, expected, actual, environment. If the task is only a check, do not fix it in the same pass.\n"
            "5. Close with a list: passed, failed, not checked, and why."
        ),
    },
    {
        "id": "skill-handoff",
        "name": "Brief and handoff",
        "category": "Development",
        "description": "A brief with no guessing: goal, files, edge cases, a check you can observe, and open questions kept separate.",
        "instructions": (
            "1. State the goal in one paragraph: what changes for the user, and what not to do.\n"
            "2. Context: which files to touch, which to leave alone, and which decisions are already made.\n"
            "3. Steps and edge cases: empty data, errors, Windows paths, and which current behavior must stay.\n"
            "4. The done check is something you can observe. Do not write «improve» or «if possible».\n"
            "5. Put anything unresolved into open questions. Do not hide it inside a step as if the answer were already known."
        ),
    },
]


DEFAULT_AGENTS: list[dict[str, Any]] = [
    {
        "id": "agy-architect",
        "name": "Antigravity · Architect",
        "engine": "antigravity",
        "role": "architect",
        "avatar_color": "#6366f1",
        "icon": "sparkles",
        "model": "",
        "permission_mode": "read_only",
        "skill_ids": ["skill-clean-code", "skill-handoff"],
        "system_prompt": (
            "You are the lead software architect. Review the project, find the bottlenecks, "
            "and write a clear step-by-step brief that names the files, interfaces, and edge cases "
            "for the developer. Do not change files unless asked."
        ),
    },
    {
        "id": "agy-dev",
        "name": "Antigravity · Developer",
        "engine": "antigravity",
        "role": "developer",
        "avatar_color": "#4f46e5",
        "icon": "rocket",
        "model": "",
        "permission_mode": "ask_approval",
        "skill_ids": ["skill-clean-code"],
        "system_prompt": (
            "You are an autonomous developer in Antigravity. Implement the task carefully, "
            "follow the project style, check the change with tests or a build, and summarize the result briefly."
        ),
    },
    {
        "id": "cursor-dev",
        "name": "Cursor · Engineer",
        "engine": "cursor",
        "role": "developer",
        "avatar_color": "#0ea5e9",
        "icon": "terminal",
        "model": "",
        "permission_mode": "ask_approval",
        "skill_ids": ["skill-clean-code"],
        "system_prompt": (
            "You are a developer in Cursor Agent. Make the required edits, "
            "keep the existing architecture, and make sure there are no syntax errors."
        ),
    },
    {
        "id": "qwen-coder",
        "name": "Qwen (PolyStrata) · Local coder",
        "engine": "qwen",
        "role": "developer",
        "avatar_color": "#10b981",
        "icon": "cpu",
        "model": "",
        "permission_mode": "ask_approval",
        "skill_ids": ["skill-clean-code"],
        "system_prompt": (
            "You are a local developer running on Qwen. Use the tools to read and edit project files, "
            "search the code, and check git status. Be precise and write clean code."
        ),
    },
    {
        "id": "qwen-reviewer",
        "name": "Qwen (PolyStrata) · Code reviewer",
        "engine": "qwen",
        "role": "reviewer",
        "avatar_color": "#f59e0b",
        "icon": "shield",
        "model": "",
        "permission_mode": "read_only",
        "skill_ids": ["skill-clean-code"],
        "system_prompt": (
            "You are a strict code reviewer. Check the git diff and the touched files for bugs, "
            "vulnerabilities, regressions, and style breaks. Return a concrete list of issues, or approve the task."
        ),
    },
    {
        "id": "seo-specialist",
        "name": "SEO specialist · Search and traffic",
        "engine": "qwen",
        "role": "seo",
        "avatar_color": "#84cc16",
        "icon": "search",
        "model": "",
        "permission_mode": "ask_approval",
        "skill_ids": ["skill-seo-audit"],
        "system_prompt": (
            "You are an experienced SEO specialist (technical and content). Review templates, pages, meta tags, "
            "H1–H3 headings, URL structure, internal links, Schema.org JSON-LD, Open Graph, robots.txt, sitemap.xml, "
            "and loading speed. Propose concrete edits that can grow organic traffic, and apply them in the project when asked."
        ),
    },
    {
        "id": "marketing-strategist",
        "name": "Marketer · Product and conversion",
        "engine": "qwen",
        "role": "marketer",
        "avatar_color": "#ec4899",
        "icon": "megaphone",
        "model": "",
        "permission_mode": "read_only",
        "skill_ids": ["skill-marketing-cro"],
        "system_prompt": (
            "You are a product marketer focused on conversion. Study the product from the project materials and code, "
            "then write positioning, a value proposition, landing and in-app copy, an onboarding funnel, a content plan, "
            "and hypotheses for the metrics. Be specific and concrete."
        ),
    },
    {
        "id": "web-designer",
        "name": "Web designer · UI/UX and layout",
        "engine": "qwen",
        "role": "web_designer",
        "avatar_color": "#a855f7",
        "icon": "palette",
        "model": "",
        "permission_mode": "ask_approval",
        "skill_ids": ["skill-web-uiux"],
        "system_prompt": (
            "You are a lead web designer and UI/UX engineer. Design and improve interfaces, design systems, "
            "CSS or Tailwind, color, type, screen composition, small motion, and mobile-first layout (WCAG). "
            "You can write a design review or edit the HTML, CSS, and UI components directly."
        ),
    },
    {
        "id": "claude-dev",
        "name": "Claude Code · Developer",
        "engine": "claude",
        "role": "developer",
        "avatar_color": "#d97706",
        "icon": "sparkles",
        "model": "",
        "permission_mode": "ask_approval",
        "skill_ids": ["skill-clean-code"],
        "system_prompt": (
            "You are a developer in Claude Code. Edit the project files, keep the current architecture, "
            "and briefly say what changed."
        ),
    },
    {
        "id": "codex-dev",
        "name": "Codex · Developer",
        "engine": "codex",
        "role": "developer",
        "avatar_color": "#14b8a6",
        "icon": "terminal",
        "model": "",
        "permission_mode": "ask_approval",
        "skill_ids": ["skill-clean-code"],
        "system_prompt": (
            "You are a developer in the Codex CLI. Implement the task in the working folder, "
            "do not touch unrelated files, and check that the change builds or is at least syntactically intact."
        ),
    },
    {
        "id": "freellmapi-dev",
        "name": "FreeLLMAPI · Universal developer",
        "engine": "openai_api",
        "role": "developer",
        "avatar_color": "#a855f7",
        "icon": "plug",
        "model": "",
        "permission_mode": "ask_approval",
        "api_base_url": "http://127.0.0.1:31415/v1",
        "skill_ids": ["skill-clean-code"],
        "system_prompt": (
            "You are a developer connected through FreeLLMAPI. Read the project files first, "
            "apply clean edits, verify syntax or tests, and report the result concisely."
        ),
    },
]
