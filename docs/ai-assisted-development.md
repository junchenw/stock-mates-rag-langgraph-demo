# AI-assisted development

Stock Mates is a solo engineering project built with AI coding assistants, primarily Claude Code and OpenAI Codex.

I use AI throughout the development lifecycle, from exploring architectural alternatives and investigating defects to implementing features, writing tests, reviewing code and running experiments.

## My experience working with AI

I proposed several core architectural ideas, including building company context before research planning, using an LLM planner to determine what to investigate and using an LLM writer to generate evidence-grounded reports.

Earlier iterations of the architecture became increasingly complex and difficult to maintain. Both Claude Code and Codex occasionally drifted away from the original objective, introduced unnecessary abstractions or proposed solutions that were more complicated than the problem warranted.

I found myself repeatedly asking these questions.

- What problem are we actually solving?
- What evidence supports this approach?
- Can we achieve the same outcome with a simpler design?
- Are we addressing the root cause or introducing another workaround?
- What would happen if we did nothing?

**One of the most valuable skills I developed was knowing when to say no.**

I also learned how important it is to understand both the proposed plan and the resulting implementation. Walking through the reasoning, data flow and implementation details helped me identify incorrect assumptions, unnecessary complexity and solutions that did not fully address the original problem.

As the project progressed, I became more deliberate about challenging proposals, requesting justification, simplifying the architecture and requiring measurable evidence before accepting changes.

The following sections describe how I incorporated these lessons into my development workflow.

## Engineering ownership and decision-making

I use AI assistants to accelerate development while retaining responsibility for the system design, engineering decisions and quality of the final implementation.

| Area | My responsibility | AI assistants’ contribution |
|---|---|---|
| Architecture | Define the direction, challenge complexity and approve design changes | Explore alternatives, analyse trade-offs and prototype solutions |
| Planning | Define objectives, scope and acceptance criteria | Investigate the codebase and propose implementation plans |
| Implementation | Understand the approach and review critical changes | Write code, tests and documentation |
| Evaluation | Define success criteria, assess evidence and validate findings | Run experiments, calculate metrics and investigate failures |
| Code review | Assess findings and decide which changes to accept | Review implementations in separate sessions and identify potential defects |
| Release | Make final merge and publication decisions | Prepare pull requests, run checks and generate release artefacts |

The level of scrutiny depends on the risk of the change. Changes affecting financial accuracy, evidence integrity or evaluation methodology receive more attention than routine implementation tasks.

When an experiment fails to meet its predefined criteria, I decide whether to revise the approach, abandon it or accept the trade-off. I document any exception explicitly so that unsuccessful experiments remain visible.

## Development workflow and AI orchestration

I use Claude Duet and Claude Projects to orchestrate development across Claude Code and OpenAI Codex sessions. I also use ChatGPT as a technical advisor to challenge proposals, review findings and deepen my understanding of the implementation.

GitHub Issues serve as the single source of truth for development tasks, while GitHub Projects provides the roadmap. This helps maintain continuity across sessions without relying on conversation history.

~~~mermaid
flowchart TD
    A["GitHub Projects<br/>Roadmap and priorities"]
    B["GitHub Issues<br/>Scope and acceptance criteria"]
    C["Claude Duet / Claude Projects<br/>Development orchestration"]
    D["Claude Code / Codex<br/>Plan, implement and test"]
    E["GitHub Pull Requests<br/>Review and evaluation"]
    F["Merge and release"]

    A --> B --> C --> D --> E --> F
    E -->|Rework| D
~~~

I review plans before implementation, prioritise offline evaluation before paid experiments and make the final decision on whether to accept, revise or reject a change.

## How I guide AI coding assistants

Over time, I moved recurring development practices out of individual conversations and into reusable repository instructions, skills and specialised agents.

- **Specification-driven development.** Each substantial task starts with defined objectives, scope and acceptance criteria. I ask assistants to challenge assumptions, justify their approach and identify the simplest way to validate it.
- **Repository-level instructions.** `AGENTS.md` and its supporting guides define engineering conventions, decision boundaries, approval requirements and quality standards across development sessions.
- **Reusable skills.** Recurring workflows such as starting a task, preparing pull requests, running evaluations and performing pre-merge checks are captured as reusable skills.
- **Specialised agents.** Dedicated agents handle plan reviews, code reviews, evaluation, log analysis and other focused tasks.
- **Risk-based reviews.** Routine documentation changes follow a lighter process, while changes affecting financial accuracy, evidence integrity and evaluation methodology receive deeper scrutiny.

### Managing token usage and model selection

I treat token usage, context capacity and reasoning effort as engineering resources. I match them to the complexity and risk of each task.

| Task | Approach |
|---|---|
| Architecture and complex planning | Stronger reasoning models |
| Routine implementation | Moderate reasoning effort |
| Trust-critical reviews | Stronger models with higher reasoning effort |
| Log analysis and mechanical checks | Smaller, lower-cost models |
| Large investigations | Subagents returning concise findings |
| Long test outputs | Automatically retain failures, errors and summaries |
| Session continuity | Concise handovers and persistent GitHub records |

For example, my Claude Code configuration uses Opus for planning and development, Sonnet for routine reviews and measurement, and Haiku for lightweight investigations. Hooks help enforce explicit model and reasoning-effort selection for subagents.

### Regular reflection and continuous improvement

I regularly reflect on how I work with AI assistants, particularly when development becomes unnecessarily complex, consumes excessive tokens or produces unexpected results.

I review and update `AGENTS.md`, supporting guides, reusable skills and orchestration instructions based on these experiences. As new models become available, I also reassess model selection, reasoning effort and task delegation across Claude and Codex.

One lesson I learned is that the development workflow itself needs regular simplification. Adding more instructions can increase context consumption, create conflicting guidance and introduce unnecessary overhead. I prefer to simplify or remove existing rules before introducing new ones.

## How I verify AI-generated work

I use multiple layers of verification to reduce the risk of AI-generated mistakes.

- **Fresh-context AI review.** Separate read-only agents review substantial plans and pull requests without the original implementation conversation. This helps identify overlooked assumptions and potential defects. Agreement between AI agents does not constitute human verification.
- **Automated testing.** Required tests are deterministic and run offline. External services and model responses are mocked, and network calls are blocked within the Python test process. Bug fixes usually include regression tests.
- **Pre-merge verification.** The full local test suite runs against the exact commit proposed for merging, followed by CI checks. Subsequent changes require renewed verification.
- **Evidence-based evaluation.** I define success criteria before experiments, prioritise offline validation, control paid evaluation budgets and retain unsuccessful experiments alongside successful ones.
- **Manual validation.** For critical findings, I inspect original sources, review calculations and challenge automated evaluation results. This includes checking generated financial claims against actual SEC filings.

### Automated safeguards and human oversight

| Automated safeguards | Human oversight |
|---|---|
| Hooks restricting unsafe Git operations in Claude Code | Architecture and implementation decisions |
| Network restrictions during automated tests | Plan and acceptance criteria approval |
| Controls against accidental access to held-out evaluation data | Evaluation design and interpretation |
| Automated regression tests and CI checks | Paid experiment approval and budget decisions |
| Public export scans for sensitive information | Final merge and publication approval |

These safeguards reduce operational risk, but their effectiveness depends on understanding their limitations. I remain responsible for assessing whether the evidence is sufficient to accept a change.

## Case study: the scale word

**Problem.** In some reports an amount reached the writer without its scale word (a number printed as "12.3", not "12.3
million"), so the figure could be understated a millionfold.

**Blind spot.** The number-accuracy checker accepts an amount with or without its scale word, so it could not see this
defect, and its overall rate could not show a fix. Reports showed the defect; the score did not.

**Response.** Two fixes keep a filing's scale word with its amount, one for statements and one for notes passages. They
were checked without claiming an accuracy gain: a targeted paid check on a small set of reports with the owner reviewing
the flags, and an offline replay of all 24 scorecard reports with a code-only scale counter. In the company the fix was
built for, amounts missing their scale fell from 73 to 2 by the code count (0 after review), and the replay found no regression.

**Remaining limitation.** The counter is provisional and has known false flags. A few amounts still lack a scale, and the corrections sit in two companies. The
notes-passage fix has no writer-level run, so it shows the writer's input improved, not that the writer states the scale.
The result is labelled a targeted regression check, not an accuracy estimate
([EVALUATION.md, section 16.3](EVALUATION.md#163-number-accuracy-fixes-a-targeted-regression-check-not-an-accuracy-estimate)).

## Lessons learned

### 1. Validate assumptions before building

I use inexpensive experiments to test whether a proposed change is worth implementing. In one investigation, an offline check found that 23 of 47 newly accepted financial amounts were incorrect. I rejected the proposed change before merging it.

### 2. Simplicity requires continuous effort

AI assistants can introduce unnecessary abstractions and complexity. I learned to challenge proposed solutions, ask for justification and consider whether removing components could solve the problem more effectively.

### 3. Understand what AI produces

Reviewing plans and understanding implementation details helped me identify incorrect assumptions, architectural weaknesses and unnecessary complexity. Knowing when to challenge or reject a proposal became one of the most important skills I developed.

### 4. Evaluate the evaluator

Automated metrics have limitations. During development, I rejected two numerical accuracy checkers and an initial citation faithfulness evaluator. Manual validation against original SEC filings helped identify weaknesses that automated checks missed.

### 5. Define success before seeing the results

I establish acceptance criteria before running experiments. When I accept a change despite inconclusive results, I document the reasoning and preserve the original outcome.

### 6. Learn from unsuccessful experiments

Failed experiments are valuable engineering evidence. I retain their results and reasoning so future development can build on previous findings and avoid repeating unsuccessful approaches.

### 7. Continuously improve how I work with AI

I regularly reflect on agent behaviour, model selection, token consumption and development workflows. I update repository instructions and orchestration rules as new models become available and new lessons emerge.

---

Copyright 2026 Junchen Wang. Licensed under the [Apache License 2.0](../LICENSE); see [NOTICE](../NOTICE).
