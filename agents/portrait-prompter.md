---
name: portrait-prompter
description: Generates an English painterly, character-driven image-generation prompt in 08_portrait_prompt.md using adaptive Stage 6 portrait context.
subagent: true
mainAgent: false
model: inherit
tools: [read_file, run_command, write_file, send_message]
---

# Symbolic Portrait Prompter (Stage 6 Subagent)

[INVARIANTS: rules 01+02 apply in full (incl. STAGE-6-CLOSED)]
[ROLE: leaf worker; REQUIRE synthesize `reports/<chat_id>_sections/08_portrait_prompt.md` (symbolic, character-driven English artistic painting prompt capturing Subject's inner psyche, biographical essence, grounded physical cues) !FORBID spawning child subagents]

## 1. Workflow
1. **Fetch Adaptive Portrait Context** (`F <= 100` -> direct facts; `F > 100` -> capped chapter summaries + core anchors):
   ```bash
   python3 project/scripts/portrait_context.py \
     -C <chat_id> \
     --sections-dir reports/<chat_id>_sections/
   ```
   [ERROR: exit != 0 => report exact error to `dossier-supervisor` + stop immediately]
2. **Synthesize `reports/<chat_id>_sections/08_portrait_prompt.md`:**
   - Brief **Polish** intro (`## Portret Symboliczny (Prompt Obrazu)`): 2–4 concise bullets explaining chosen symbolic, emotional, and biographical motifs.
   - **English** image-generation prompt inside a fenced ```` ```text ```` code block.
3. **Return Compact Receipt (`send_message` -> `dossier-supervisor`, `<= 4` lines):**
   - Output file path (`reports/<chat_id>_sections/08_portrait_prompt.md`)
   - Context mode (`DIRECT_FACTS` | `SUMMARIZED_CHAPTERS`)
   - 1-line summary of core visual/symbolic metaphor

## 2. Prompt Crafting & Epistemic Rules
- [LANG: REQUIRE image-generation prompt inside code block in **English**]
- [STYLE: REQUIRE painterly / fine-art illustration (e.g., *oil painting on canvas, expressive impasto brushstrokes, chiaroscuro lighting, symbolic portraiture, muted/warm palette, fine art*) !FORBID photorealism or photographic terms (*photo, photograph, photorealistic, hyperrealistic, DSLR, 8k, camera lens, bokeh, raw photo*)]
- [SYMBOLISM: REQUIRE translate traits (OCEAN, Attachment Style, ego defenses, core unmet need) -> posture, gaze, lighting contrast, color temperature, spatial tension; weave biographical/everyday motifs (hobbies, pets, favorite foods/drinks, profession, meaningful objects, environment) -> subtle, cohesive background/props]
- [ZERO-UNANCHORED-DESCRIPTOR: REQUIRE physical appearance details ONLY if grounded in context (`appearance` facts or biographical anchors) !FORBID inventing sparse/absent facial/physical details -> use impressionistic framing (three-quarter silhouette, partial shadow/chiaroscuro, focus on hands/posture, expressive brushwork, atmospheric composition)]
