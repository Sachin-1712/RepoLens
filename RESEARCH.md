# What happens after the answer?

Desk research, December 13, 2026. Compared public product descriptions, documentation and specific user reports. Code Wiki returned a JS shell and DeepWiki challenged automated page access; UX notes use documented flows, not a hands-on timing study. Comments are examples, not estimates of error rates.

| Product | How it helps | Friction and design consequence |
| --- | --- | --- |
| [Code Wiki](https://codewiki.google) | [Google's walkthrough](https://developers.googleblog.com/en/introducing-code-wiki-accelerating-your-code-understanding/) connects refreshed narrative sections, class and sequence diagrams, Gemini chat and definition links. A reader can start with a concept. | [A reader wants revision history and PR diffs](https://news.ycombinator.com/item?id=45929546); [another still checks source first](https://news.ycombinator.com/item?id=45932407). Display the commit and preserve links across updates. |
| [DeepWiki](https://deepwiki.com) | [Cognition documents](https://docs.devin.ai/work-with-devin/deepwiki) hierarchical pages, diagrams, source links, question answering and maintainer steering via wiki configuration. | Its troubleshooting guide covers omitted folders/components. [One reader reports being misled by generated documentation](https://news.ycombinator.com/item?id=46171834). Show actual indexed scope and implementation, not inferred coverage. |
| [Dosu](https://dosu.dev) | The homepage now emphasizes recurring agent friction, runbooks and fixes. The [public docs workspace](https://docs.dosu.dev) still pairs Ask with a browsable library, saved answers, review and integrations. | [A NocoDB user counters a bot diagnosis with the actual SQL](https://github.com/nocodb/nocodb/issues/9951#issuecomment-2520626321); [a Storybook user challenges a compatibility claim](https://github.com/storybookjs/storybook/issues/31988#issuecomment-3048680173). These concern the Q&A bot, not the newer platform. Make evidence easy to share in review and avoid unsupported diagnoses. |

## Decision

Source links are table stakes. A valid range can still be irrelevant, and relevant code need not imply the generated explanation. Measuring link validity alone rewards a tool for citing anything. Compare the first result with independently recorded definition spans, count misses, and show the original lines without a network round trip to a forge. Prefer a small reproducible lookup task over claiming to verify arbitrary reasoning. Defer another agent interface until the evidence contract is useful on its own.

**Positioning:** For a reviewer asking where a behavior lives, RepoLens makes the answer itself inspectable: a definition, its own documentation and exact lines at a fixed revision, with a public regression test for finding the right span. Compete on the cost of checking a lookup, not breadth of wiki prose or autonomous triage. No head-to-head accuracy advantage has been established.
