# AI Agent Workflow for Short Video Strategy

*Draft v4 · December 28, 2026*

## Summary

LEO turns audience data into short videos for each segment and learns from the results. **LEO CDP** decides who to reach and why. **LEO Video Creator** produces the video. A person approves at three gates.

The first thing to prove: a segment variant beats the master video with the same segment in a controlled test. Public channels are YouTube, Facebook and TikTok. Add one owned channel, such as email or your app, to measure segments.

## Product direction

- Generic AI video tools generate content from prompts.
- LEO understands the audience, campaign context and content strategy.
- LEO creates variations for relevant audience segments.
- LEO measures performance and learns from previous campaigns.

```
Audience Data
  ↓
Content Intelligence
  ↓
AI Creation
  ↓
Personalized Distribution
  ↓
Performance Data
  ↓
Continuous Learning ↺
```

- **LEO CDP → Video Creator:** Segment brief: segment ID, size, aggregated interests, channel, consent purpose
- **Inside Video Creator:** A readable Markdown script that converts to a JSON job
- **Channels → LEO CDP:** Post IDs, metrics and tracked link clicks

A proposed mapping to the LEO CDP 2.0 loop:

- **Experience:** Audience events and past video results
- **Learned Model:** Playbook and performance history
- **Kernel / Lens:** Brand rules, objective and consent purpose
- **Perception:** Research signals
- **Interpretation:** Idea scoring and segment choice
- **Action:** Create and publish
- **New Experience:** Metrics and clicks fed back

## Video-Content-Canvas

- **1. Mindset (Tư duy)**
  - What it covers: Differentiation, strategy, multichannel, virality
  - How the system uses it: Brief and idea scoring
- **2. Resources (Tài nguyên)**
  - What it covers: People, technique, technology and AI, budget
  - How the system uses it: Limits and roles
- **3. Process (Quy trình)**
  - What it covers: Analysis, design, production, publishing
  - How the system uses it: State machine
- **4. Creativity (Sáng tạo)**
  - What it covers: New angles, idea formation, planning, system
  - How the system uses it: Series and experiments

## Workflow

```
1. Choose goal (Chọn mục tiêu)
   ↓
2. Enter idea (Nhập ý tưởng)
   ✋ Gate 1: idea
   ↓
3. AI script (Tạo kịch bản AI)
   ✋ Gate 2: script
   ↓
4. Create assets (Tạo tư liệu)
   ↓
5. Edit (Biên tập)
   ✋ Gate 3: final video
   ↓
6. Export and share (Xuất & Chia sẻ)
   ↓
Measure and learn ↺ step 1
```

## Agents

- **Strategy**
  - Layer: CDP
  - Reads: Goal, audience data, past results
  - Writes: Campaign brief, objective
  - Done when: A person accepts the brief
- **Research**
  - Layer: CDP
  - Reads: Brief, comments, trends
  - Writes: Signals with source and date
  - Done when: Each signal has a source
- **Idea**
  - Layer: CDP
  - Reads: Signals, playbook
  - Writes: Topic, series, score
  - Done when: Ideas are ranked
- **Personalization**
  - Layer: CDP
  - Reads: Segment brief
  - Writes: Audience block, variant records
  - Done when: Up to 3 variants are defined
- **Script**
  - Layer: Video Creator
  - Reads: Approved idea
  - Writes: Script version, hook type
  - Done when: Script and job file validate
- **Critic**
  - Layer: Both
  - Reads: Script or final video
  - Writes: Pass or specific fixes
  - Done when: Checklist passes
- **Storyboard**
  - Layer: Video Creator
  - Reads: Approved script
  - Writes: Storyboard version
  - Done when: Each line has a shot
- **Asset**
  - Layer: Video Creator
  - Reads: Storyboard
  - Writes: Images, clips, voice, asset log
  - Done when: Each asset has a licence
- **Editor**
  - Layer: Video Creator
  - Reads: Assets
  - Writes: Rendered video
  - Done when: Technical checks pass
- **Publisher**
  - Layer: Video Creator
  - Reads: Approved video
  - Writes: Post IDs and times
  - Done when: Channel confirms the post
- **Analytics**
  - Layer: CDP
  - Reads: Post IDs, clicks
  - Writes: Metric snapshots, diagnosis
  - Done when: 7-day snapshot exists
- **Learning**
  - Layer: CDP
  - Reads: Snapshots, experiments
  - Writes: Playbook proposals
  - Done when: A person accepts or rejects

## Orchestration

The orchestrator is ordinary code, and only it changes `status`.

- **idea → approved:** Gate 1
- **approved → scripted:** Critic passes and Gate 2
- **scripted → produced:** Render completes and technical checks pass
- **produced → published:** Gate 3 and the channel confirms the post
- **published → analyzed:** 7-day snapshot collected
- **any → rejected:** A person rejects
- **any → blocked:** Retries or budget exhausted

- Each agent writes only its own fields. A write with an old `revision` is refused.
- Editing after an approval clears that approval and all later ones.
- Allow two retries for a failed step and two Critic revision rounds, then ask a person.
- Before retrying an upload, check the channel and `post_id` to avoid posting twice.
- Stop before spending more than `cost.limit`.

## Content rules

The brief states one goal, the target viewer, each channel’s role, the difference from similar channels, content pillars, banned topics and the budget.

- **Differentiation**
  - Weight: 25
  - A high score means: An angle similar channels have not used
- **Audience and goal fit**
  - Weight: 25
  - A high score means: Answers a known need and serves the goal
- **Potential to be shared**
  - Weight: 20
  - A high score means: A viewer has a reason to send it on
- **Evidence of demand**
  - Weight: 15
  - A high score means: Sourced comments, searches or past results
- **Feasibility**
  - Weight: 15
  - A high score means: Current people and tools can make it

Scripts run 20–45 seconds: hook (0–3 s), context, two or three value beats, payoff, one call to action.

The Critic checklist:

- [ ] The video delivers what the hook promises.
- [ ] Every factual claim has a source.
- [ ] Brand voice is consistent and there is one call to action.
- [ ] No personal data appears.
- [ ] Assets are licensed and the AI label decision is recorded.
- [ ] Subtitles match the voice.

## Personalization

Each variant is its own record, linked by `master_video_id`, and passes Gate 3 separately.

- Change the hook, example and call to action. Keep facts and claims the same.
- Create at most three variants per master at first.
- Give agents segment descriptions and aggregated traits, never names, contacts or individual profiles.

## Production and publishing

Generate voice first, so that its real timing drives the edit. Check 9:16 at 1080×1920, a consistent audio level and subtitles clear of platform buttons.

- **TikTok:** API posts stay private until the app [passes an audit](https://developers.tiktok.com/docs/en/content-posting-api-get-started?enter_method=left_navigation). The posting screen needs a preview and consent, with [no promotional watermarks](https://developers.tiktok.com/doc/content-sharing-guidelines/).
- **YouTube:** The private-only limit for unverified projects was [lifted on 2 November 2026](https://developers.google.cn/youtube/data/revision_history.md.txt). Declare realistic synthetic media and paid placement.
- **Facebook:** Confirm Reels publishing permissions and app review. These were not checked for this draft.

Post by hand until each channel’s automation has been tested.

## Measurement

Collect snapshots at 24 hours, 72 hours, 7 days and 28 days.

- **Early hold:** Share of viewers still watching after the hook; definitions differ by channel
- **Average watched:** Average watch time ÷ video length
- **Share, save, follow rates:** Count ÷ views × 1,000
- **Click rate:** Unique clickers ÷ recipients on an owned channel

- A third-party developer reports that TikTok’s Display API [does not return watch time](https://github.com/trypostit/trypost/issues/380). Plan to import it from TikTok Studio.
- YouTube now [counts a view from the first frame](https://developers.google.cn/youtube/data/revision_history.md.txt). Store `engaged_views` too and compare rates within one channel.
- Missing metrics stay `null`, never zero.

- **Viewers leave early**
  - Likely area to fix: Hook or first frame
  - Next test: Same topic, new opening
- **Drop in the middle**
  - Likely area to fix: Pacing or unclear beat
  - Next test: Cut or reorder it
- **Watched but rarely shared**
  - Likely area to fix: Weak payoff
  - Next test: Add a checklist or example
- **Views but few follows**
  - Likely area to fix: Weak fit or call to action
  - Next test: Turn it into a series
- **Watched but few clicks**
  - Likely area to fix: Offer or link
  - Next test: Change the call to action

## Proving personalization works

Split one consented segment at random on an owned channel. Send half the master and half the variant, at the same time, with the same message.

Decide the group size before sending. For a starting click rate of 3%:

- **4%:** about 5,300
- **4.5%:** about 2,500
- **6%:** about 750

These use a two-sided 5% significance level and 80% power. Public organic posts cannot be randomized this way, so treat their differences as hints. Compare medians over at least 5 videos per variant type.

Tag links so results return to the right video, with no personal data in the URL:

```
?utm_source=email
&utm_campaign=campaign-2027-001
&utm_content=video-2027-W01-03
```

## Privacy and compliance

Vietnam’s Personal Data Protection Law 91/2025 and Decree 356 have been [in force since 1 January 2026](https://www.vietnam-briefing.com/doing-business-guide/vietnam/company-establishment/vietnam-personal-data-privacy-law). Ask a lawyer to check the design before using real customer data.

- Using customer data for advertising [needs consent](https://www.dpo-india.com/Resources/Privacy_Regulations_in_Asia_Pacific_Countries/Vietnam-Personal-Data-Protection-Law%28PDPL%2926.06.25-Law-No.91-2025-QH15.pdf), and people can ask to stop. Default consent [is not accepted](https://www.lexology.com/library/detail.aspx?g=79141b10-88cb-46df-bf79-9ae27704661a).
- Advertising email also has [consent, labelling and opt-out rules](https://revexa.io/en/blog/is-cold-email-legal-in-vietnam).
- Sending personal data abroad can require a [transfer impact assessment](https://bewiseapps.com/doing-business-in-vietnam/intellectual-property-data-and-technology/personal-data-protection). Keep it out of prompts to foreign AI services.

## Resources and weekly rhythm

- **People:** A named approver for each gate
- **Technique:** A quality checklist and one video template
- **Technology and AI:** LEO Video Creator, a state database, AI script, image and voice services
- **Budget:** Cost limits per video and month, plus promotion

- **Monday**
  - Work: Results, research, ideas
  - Human task: Gate 1
- **Tuesday**
  - Work: Scripts and variants
  - Human task: Gate 2
- **Wednesday–Thursday**
  - Work: Assets and editing
  - Human task: Gate 3
- **Friday**
  - Work: Plan distribution
  - Human task: Check the calendar
- **Daily**
  - Work: Collect metrics
  - Human task: Reply to comments

Plan in series. Start with about 70% proven formats, 20% variations and 10% new ideas.

## State schema

One record per video or variant. This example is a variant with illustrative values.

```json
{
  "schema_version": "2.0",
  "revision": 7,
  "campaign_id": "campaign-2027-001",
  "video_id": "video-2027-W01-03",
  "master_video_id": "video-2027-W01-01",
  "series": "how-to",
  "topic": "future-of-ai-marketing",
  "objective": "audience_growth",
  "status": "published",
  "hook_type": "surprising_result",
  "experiment": {
    "experiment_id": "exp-001",
    "variable": "hook_type",
    "arm": "surprising_result"
  },
  "audience": {
    "segment_id": "marketing_professionals",
    "personalization_level": "segment",
    "consent_purpose": "marketing_content"
  },
  "script": {
    "version": 2
  },
  "production": {
    "storyboard_version": 1,
    "asset_status": "completed",
    "render_status": "completed"
  },
  "approvals": {
    "idea": true,
    "script": true,
    "final_video": true
  },
  "approval_log": [
    {
      "gate": "script",
      "decision": "approved",
      "script_version": 2,
      "by": "editor-01",
      "at": "2027-01-05T09:00:00+07:00"
    }
  ],
  "posts": [
    {
      "channel": "tiktok",
      "post_id": "example-post-id",
      "published_at": "2027-01-08T19:00:00+07:00",
      "url": null
    }
  ],
  "metrics": [
    {
      "channel": "tiktok",
      "post_id": "example-post-id",
      "age_hours": 24,
      "collected_at": null,
      "source": "csv",
      "distribution": "organic",
      "views": null,
      "engaged_views": null,
      "early_hold_pct": null,
      "avg_watch_pct": null,
      "shares": null,
      "saves": null,
      "followers_gained": null,
      "link_clicks": null
    }
  ],
  "cost": {
    "currency": "USD",
    "total": 0,
    "limit": null
  }
}
```

- `approvals.script` is the only script approval flag. The log records who approved which version.
- `master_video_id` is `null` on a master.
- `experiment` is `null` when nothing is being tested.
- Keep paid and organic metrics in separate entries.
- The record holds segment IDs, never personal data.

## Roadmap

- **1. Weeks 1–2**
  - Build: State records; Strategy, Idea, Script and Critic agents
  - Move on when: 10 scripts pass Gate 2
- **2. Weeks 3–4**
  - Build: Production in LEO Video Creator
  - Move on when: 5 videos pass Gate 3 within budget
- **3. Weeks 5–6**
  - Build: Manual posting, metric import, tracked links
  - Move on when: Each post has a 7-day snapshot
- **4. Weeks 7–10**
  - Build: LEO CDP segment briefs and one randomized test
  - Move on when: The planned group size is reached
- **5. Later**
  - Build: Publishing APIs and the Learning agent
  - Move on when: Each automated channel works without double posts

## Risks

- **Segments too small to measure:** Merge segments or test bigger differences
- **Invented facts:** Require sources and keep human gates
- **Missing consent:** Check consent purpose before using a segment
- **Platform rules change:** One adapter per channel; recheck each quarter
- **Approval becomes a bottleneck:** Batch reviews and cap weekly volume

## Open decisions

- Which LEO Video Creator steps can agents call today?
- Which owned channel comes first, and how many consented people are in each segment?
- Who approves each gate?
- What is the monthly budget?

Platform and legal notes were checked on 28 December 2026.
