# Inside LEO Video Creator | From Source Evidence to a Finished MP4

> Which stage of an evidence-grounded AI video pipeline matters most to you?

## Keywords

LEO Video Creator · AI video pipeline · LangGraph · evidence-grounded content · source verification · narration · text-to-speech · summary scenes · subtitles · resumable workflow · artifact store

## Topic

Take viewers inside the LEO Video Creator architecture and explain how it transforms a topic, source notes, and optional images into a complete narrated MP4.

Follow the actual implementation in leo_video_pipeline/pipeline.py, explaining the purpose, inputs, processing logic, and outputs of each stage.

The central idea: A reliable AI-generated video is not produced by a single prompt. It is engineered through a sequence of specialized, verifiable processing stages.
## Source notes

### VERIFIED IMPLEMENTATION FACT
This brief describes the current Python implementation. Treat the stages, artifacts, and safeguards below as the factual source of truth. Do not invent external services, hidden stages, performance figures, or publishing behavior.

### TEN-STAGE EXECUTION ORDER
The pipeline uses a LangGraph state machine with these stages in order:
1. Analyze source images.
2. Enrich the content brief.
3. Verify the enriched content against the supplied evidence.
4. Write the narration plan.
5. Extract key takeaways.
6. Generate summary scenes.
7. Plan the visuals.
8. Create narration audio.
9. Render the scenes.
10. Assemble the final video.
<!-- -->
Each completed stage writes its outputs to the artifact store and records a receipt containing specification, dependency, and output fingerprints.

### SOURCE INPUTS
The pipeline can analyze one or more supported source images. In an image-free request, the vision stage returns an explicit “No images supplied” result instead of calling an image analysis provider.

The topic and keywords guide the content prompts. Source notes are supplied as high-priority user evidence. The current enrichment and verification flow checks generated claims against the complete supplied evidence rather than relying on unverified web knowledge.

### EVIDENCE-FIRST CONTENT
Image analysis produces structured descriptions, readable text, evidence, concepts, and an overall visual context. Content enrichment produces a learning objective, key messages, verified facts, interpretations, missing evidence, a narrative arc, and a closing takeaway.

The verification stage reconciles the enriched brief with the image evidence and source notes before narration is written.

### NARRATION AND TAKEAWAYS
The narration stage creates an opening-led spoken plan with segment IDs, section labels, purposes, key ideas, complete narration, emphasis words, optional timing constraints, and source-image references.

When summaries are enabled, the takeaway stage requires exactly three distinct, ranked ideas. Each idea must have supporting evidence and remain connected to the approved editorial narration.

### TWO-SCENE SUMMARY
The summary generator creates exactly two sequential scenes when summaries are enabled:
- Scene 1 presents the ranked key ideas.
- Scene 2 provides a concise recap and attention question.
<!-- -->
The separate summary plan is merged after the editorial narration and before the final closing scene. Disabling summaries produces no summary scenes.

### VISUAL AND AUDIO FLOW
The visual planner assigns a visual treatment to each narration segment. Source images can be used when available; otherwise the plan can use text-card scenes.

Narration audio is synthesized sentence by sentence and cached as it is created. The audio stage stores the completed narration as both WAV and MP3, together with sentence timing, segment timing, and emphasis-word metadata.

### RENDERING AND ASSEMBLY
The renderer creates one scene clip for every narration segment, including merged summary segments, and then creates a separate closing card with the localized final title and call to action.

Assembly combines the rendered scenes, ASS subtitles generated from sentence timing, narration WAV, and optional background music into the final MP4. It stores the video, subtitles, and usage separately. The final result metadata records the video, voiceover, duration, segment counts, token totals, and cost.

### RESUME AND INTEGRITY SAFEGUARDS
Before running a stage, the pipeline compares its receipt with the current job specification and dependency fingerprints. A matching stage with all output artifacts present is skipped. Missing, stale, or corrupt outputs are invalidated and rebuilt.

Stored source images and background music are checked by SHA-256 before use. Checkpoint state is synchronized before moving to the next node, allowing an interrupted job to resume from the last valid stage.

### STORY ARC FOR THE VIDEO
1. Open with the practical challenge: creating a reliable video requires more than one language-model response.
2. Introduce the ten-stage, evidence-first workflow.
3. Explain the content and verification loop.
4. Show how narration becomes takeaways and two summary scenes.
5. Explain the visual and audio branches.
6. Show scene rendering and final assembly.
7. Finish with durability: fingerprints, receipts, artifact checks, and resumability.

### FACTUALITY CONSTRAINTS
- Use only the implementation facts listed above.
- Do not claim that the pipeline performs web research.
- Do not claim that it publishes to YouTube, TikTok, or any external platform.
- Do not invent generation speed, provider accuracy, uptime, or cost guarantees.
- Clearly distinguish optional inputs and disabled behavior.
- State that source images are optional in the current implementation.
- Keep technical terminology concise and explain each stage in plain language.

### VISUAL DIRECTION
Use a clean mobile-first engineering documentary style. Build a ten-step flow diagram, then show:
- source metadata and optional images entering the workflow;
- evidence verification before narration;
- separate summary, visual, and audio artifacts;
- rendered scene clips converging into subtitles, narration, and optional music;
- a final MP4 artifact card.
<!-- -->
Prefer diagrams, short labels, and text cards. Avoid depicting this architecture as a deployed smart-city system or an external agent network.

### FINAL MESSAGE
The pipeline is designed as a sequence of verifiable artifacts, not one opaque generation step. Every stage can be checked, skipped safely when unchanged, repaired when stale, and resumed from durable state.

## Settings

| Setting | Value |
|---|---|
| Author | Trieu |
| Background music | ../../sounds/bensound-sunray.mp3 |
| Input dir | . |
| Output | ../output6/leo-video-pipeline.mp4 |
| Content type | learning |
| Distribution type | long_form |
| Summary enabled | yes |
| Language | en |
| Voice | — |
| Provider | — |
| Tts provider | — |
| Revision | leo-video-pipeline-facts-v2 |
| Overwrite | no |
| Job id | — |
| Storage backend | sqlite |
| Sqlite path | ../../.video_store/state.sqlite3 |
| Database url | — |
