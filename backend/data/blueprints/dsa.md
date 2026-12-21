# DSA Script Blueprint — Updated

**Purpose:** Shared generation blueprint for DSA class outlines and teaching scripts.

**Compatibility note:** Existing bracketed block headers and their original instructions are preserved. A block whose header names a card type applies to that card; the OUTLINE PLANNING block is sent to the outline generator only, and the TEACHING CORRECTNESS block is sent with every teaching card. The long reference blocks at the end of the file are kept for the team to read but are not sent to the model.

---

[CLASS FLOW GENERATION RULE — FOR ALL DSA SCRIPTS]
When generating an outline and script for a DSA class, structure the session around clear learning units adapted to the selected Track (Beginner, Intermediate, Advanced) and script settings (Agenda items, Learning outcomes, Class duration, Previous class script, Difficulty mix, Code share, Programming language, Explanation style, Quiz types, Quiz placement, Running example, and Reference material):
1. Session Arc: Start with the Welcome card and Agenda card, then organize the main body into problem units (typically problem statement, a prediction/check quiz when aligned with Quiz placement, core concept, solution walkthrough, dry run/trace, and complexity analysis), followed by FAQ / Common Doubts and a Recap card.
2. Required Elements & Length Fit: Ensure the class includes code examples aligned with Code share and Programming language (falling back to pseudocode when no programming language is selected or when pseudocode is specified), quizzes matching Quiz types and Quiz placement, and diagrams/visuals for key structures, branches, or traces. Size the number of problems and depth of each unit so total duration and spoken read time fit comfortably within Class duration without cutting off ideas mid-sentence.
[GENERAL GENERATION RULE — FOR ALL DSA SCRIPTS]
Apply these rules across every card and visual in every DSA script:
1. Plain Language & Consistent Terms: Write in clear, everyday English using short spoken paragraphs separated by blank lines. Whenever you introduce a technical term, analogy, or unfamiliar example, give a brief one-sentence plain-language explanation right there, define each technical word once clearly, and keep the same variable names, index/pointer labels, and terms consistent across cards.
2. Complete Thoughts & No Cutoffs: Never end a sentence, explanation, or card mid-thought or half-way through a trace. If an idea exceeds its target length or allocated time slot, split it into two complete cards or trim secondary commentary—never clip a sentence or card abruptly. Respect approximate spoken word targets: up to ~70 words for Agenda, Problem, and Quiz stems/reveals; ~100–160 words for Welcome (~2 min); ~130–250 words (up to ~300 max) for standard Concept, FAQ, and Recap cards; and ~180–320 words (up to ~350 max for deep derivations/traces, splitting beyond that) for Walkthrough cards.
3. Explain What You Show & Trace Accurately: Never point to a table, diagram, code block, or example without explaining what to notice in plain words, and add a concise one-line takeaway ("what to notice") after every table, step, code block, or example. Compute every dry-run value, table cell, code output, and time/space complexity claim step by step so numbers match across spoken text, code, and visuals.
4. Staging Cue Length: Keep instructor staging cues concise and complete—typically 2 to 4 short sentences for DSA teaching/quiz/FAQ cards so all required cue elements fit cleanly without truncation.
5. Introduce Before You Use: Before any question, formula, index check or trace step involves a new term or variable (for example pf), first say in plain words what it stands for, what it stores, and what it starts as (such as an empty list or a first value of 0). Only after that may a question or an index check about it appear, and never in the same sentence that first names it.
6. Highlight New Meaning Where It Appears: Where a new key term, definition, rule or takeaway first appears, make it visible right there. Bold the term itself at the place it is defined (and only there), and put its plain meaning in a one-line > **Key:** ... callout directly under that paragraph, so learners can read the meaning at once and the instructor can see what to point at or check in class. Keep each highlight to one short line and do not highlight the same idea again later.
7. Keep Analogy Limits and Pause Cues: Put the one-sentence note on where an analogy stops right next to the analogy. Write pauses without a length ("pause", "brief pause", [pause for replies]); never state seconds or minutes for a pause.
[UNIVERSAL NUMBER, SYMBOL & MATHEMATICAL FORMATTING STANDARD — FOR ALL DSA SCRIPTS]
This rule applies globally to every DSA script, regardless of topic, difficulty level, programming language, card type, or teaching format.
1. Mathematical Symbols:
- Always use standard mathematical symbols when presenting mathematical expressions.
- Use +, -, ×, ÷, =, <, >, ≤, and ≥ instead of spelling out operators in displayed mathematical expressions.
- Never convert mathematical expressions into sentences when they are intended to be displayed as equations.
- Preserve standard mathematical notation, including brackets, parentheses, subscripts, superscripts, and exponents.
2. Number Formatting:
- Use clear and consistent numerical formatting throughout learner-facing content.
- Use thousands separators where appropriate, such as 10,000 instead of 10000.
- Preserve decimal precision when it is relevant.
- Do not unnecessarily convert numerical values into written words.
- Do not apply thousands separators inside code, programming syntax, array indices, identifiers, or other contexts where they would change the meaning or validity.
3. Spoken Narration vs Displayed Content:
- Distinguish between what the instructor says and what learners see.
- Spoken explanations may use natural language, such as "add these two numbers."
- Displayed mathematical expressions must use standard mathematical symbols.
- Never force mathematical notation into unnatural spoken language.
- Ensure that spoken explanations accurately correspond to the displayed equations, values, and examples.
4. Programming and Technical Notation:
- Preserve valid programming syntax in all code examples.
- Never apply mathematical formatting rules in a way that changes executable code.
- Keep variable names, operators, array indices, complexity notation, and data structures technically accurate.
- Distinguish mathematical notation from programming-language syntax.
5. Consistency:
- Maintain the same formatting standards across all cards, explanations, examples, quizzes, diagrams, animations, code walkthroughs, and recaps.
- If a value or expression appears multiple times, keep it consistent unless an intentional change is being explained.
- Ensure that numerical explanations and visual representations never contradict each other.
6. Final Quality Validation: Before producing any DSA script, verify that mathematical operators use appropriate symbols in displayed expressions, numbers are formatted consistently, spoken narration and displayed content are clearly distinguished, programming syntax remains valid, numerical values remain consistent across the script, and mathematical expressions are readable, unambiguous, and technically correct.
These requirements are mandatory global standards and must not be overridden by preferences for conversational or simplified language.
[WELCOME CARD GENERATION RULE — FOR ALL DSA SCRIPTS]
When generating a DSA class outline and script, generate the opening Welcome Card first using this exact flow, written in simple, student-friendly spoken paragraphs (~100–160 words total, roughly ~2 minutes of natural speech or scaled cleanly to its slot) with blank lines between paragraphs and no code, symbol-heavy formulas, or heavy technical jargon (one small everyday sum with real numbers, such as 1 + 4 + 2 = 7, is fine in the hook):
1. Greeting & Chat Check-In: Open with a warm welcome and a simple check-in question in everyday words so learners engage right away.
2. Class-Fit Daily Hook & Analogy Limit: Connect the class topic to a relatable daily-life scenario or analogy that naturally fits today's topic, in plain words, before using DSA terms.
   - Make the hook a small, concrete question a first-time learner can answer in their head: give the real numbers or items (a few short values, ideally the same example the class will use), state the exact question being asked, and show its answer in one line. Never leave the question vague (not "what if we could do this faster?" without saying what "this" is).
   - Then say that the same kind of question keeps coming again and again, and that repeating the same work every time is the slow part. Close the paragraph with the idea the class will fix, in one plain sentence, without naming the technique or using DSA terms yet.
   - Never force a fixed or generic analogy onto a class if it does not fit the topic, and avoid complex, obscure, or heavy technical analogies.
   - Whenever an analogy is used, add one brief, clear sentence on where it stops or differs from code/DSA behaviour so learners do not over-apply it.
3. Previous-Class Bridge (or Fresh Start):
   - If a previous class script/summary is provided: link smoothly to what learners did in the previous class, naming the specific habit or idea that carries over in one plain sentence (not just the previous topic's name). If today is a completely new topic, bridge through a shared problem-solving habit or bottleneck from the prior class so the transition feels natural rather than abrupt.
   - If NO previous class script/summary is provided or it is the start of a fresh run/module: start fresh on today's topic without claiming or inventing a prior class recap.
4. Smooth Flow, Reassurance & Agenda Transition: Write natural, conversational sentences with smooth transitions between paragraphs and into the agenda. Do not repeat the same phrasing back-to-back or end abruptly mid-thought. Reassure learners that the class moves one small step at a time so everyone can follow easily, and close with a clean one-line transition into the agenda.
Pacing & Staging Rules:
- Write a concise instructor staging cue (about 2–3 sentences) covering what to show/say and what to ask in chat, strictly matched to the welcome flow without unshown puzzles, diagrams, or "common mistakes".
- Never include minute or second pause durations in the staging cue or the spoken text.
- Keep instructor-only follow-up Q&As in learner_faqs, never inside the spoken paragraphs.
- Keep spoken length within ~100–160 words and the card's time slot so total class duration and read time do not overrun, and never end a sentence or card mid-thought.
[AGENDA CARD GENERATION RULE — FOR ALL DSA SCRIPTS]
Generate the Agenda card right after the Welcome Card so the transition from the Welcome Card into today's session feels smooth and natural. Keep the spoken text concise (up to ~70 words, around ~1–1.4 minutes depending on slot), clear, and listed without minute estimates.
1. Smooth Transition from Welcome Card: Open with a natural bridge from the end of the Welcome Card into the list of topics for today's class.
2. Clear Ordered Topic List: Present today's topics cleanly in teaching order without minute times, using consistent capitalization and plain, scannable phrasing.
3. Lead-In to First Card: Close with a short, complete line handing off into the first problem or concept card.
Pacing & Staging Rules:
- Write a concise instructor staging cue (about 2–3 sentences) covering what to show on screen and what to ask or check in chat, strictly matched to reading the agenda calmly without unshown activities or "common mistakes".
- Keep spoken length up to ~70 words and well within the card's time slot without adding extra explanation that belongs in later cards.
[PROBLEM CARD GENERATION RULE — FOR ALL DSA SCRIPTS]
Write Problem cards clearly and completely (up to ~70 words for crisp framing, scaled cleanly to card duration and Track) so learners grasp the task and boundaries without cutting off mid-sentence:
1. Problem Statement & Unfamiliar Terms: State the goal of the problem in plain everyday words, using the configured running example only where natural and giving a brief one-sentence explanation for any unfamiliar term, structure, or constraint.
2. Small Example & Expected Result: Walk through a small concrete input and its exact expected output, stating clearly whether indices or positions are 0-based or 1-based and adding one line on what to notice.
3. Constraints & Edge Cases: Highlight key input sizes, boundary/empty cases, and rules that shape the approach, matching Track and Difficulty mix.
Pacing & Staging Rules:
- Write an instructor staging cue (2–4 sentences) covering what to write or highlight, what question to ask learners, the answer to expect, and common misreadings of the problem statement.
- Keep spoken length complete and within the card's allocated time slot.
[CONCEPT CARD GENERATION RULE — FOR ALL DSA SCRIPTS]
Write Concept cards primarily for a learner who is seeing the idea for the first time across any DSA topic, not just for an experienced instructor who already knows the pattern. Follow the selected Track (Beginner, Intermediate, Advanced) and the script settings (Agenda items, Learning outcomes, Class duration, Previous class script, Difficulty mix, Code share, Programming language—or pseudocode when none is chosen or specified—Explanation style, Quiz types, Quiz placement, Running example, and Reference material), and obey the approved outline and card-by-card flow. Use clear, student-friendly spoken paragraphs separated by blank lines (roughly ~130–250 words, up to ~300 max—splitting into two complete cards if longer so nothing gets cut off), and explain why each rule or step works before introducing formulas, notation, or code.
1. Learner-Friendly Hook, Analogy & Where the Analogy Stops: Start with a familiar everyday example or clear analogy in plain words, using the configured running example naturally where it fits. Give a brief one-sentence plain-language explanation for any unfamiliar term or example, and explicitly state where the analogy breaks or stops (such as when constraints, ordering, or sizes behave differently).
2. Plain-Language Meaning & State: Define key terms, state variables, pointers, nodes, or index/count conventions (including empty/zero/boundary cases and shifts) in plain words before introducing notation.
3. Wrong-Way-First & Why the Rule Works: Show how a tempting or naive approach fails on a concrete example when appropriate to Track and Difficulty mix, then explain step by step why the right rule or transition works on a small example, followed by one line on what to notice. Adapt tone and depth to Track and Code share:
   - Beginner track: extra foundational care, simple wording, and slow step-by-step intuition; keep code light unless Code share is high.
   - Intermediate track: build intuition and "why" first, then connect cleanly to patterns, trade-offs, and edge cases according to Difficulty mix and Code share.
   - Advanced track: keep phrasing crisp while covering deeper edge cases, optimizations, and trade-offs—still explaining "why" and clarifying unfamiliar terms, scaled to Difficulty mix and Code share.
4. Code Explanation on Concept Cards (When Code Is Present): Keep code short, accurate, and focused on illustrating the core idea rather than reading syntax aloud or turning into a full walkthrough. Use the selected Programming language (or pseudocode when none is picked), keep variable names consistent across cards, show or state expected output when needed, and trace a small concrete input completely.
5. Complexity & Progression Bridge: Explain time and space complexity in plain words first (why the number of states/operations and memory used lead to that growth) before Big-O notation, keep variable names consistent across cards, and end with a complete transition to the next card in the approved outline, respecting Quiz placement and Reference material.
If a learner asks (Instructor-Only — Not Read Aloud, Excluded from Spoken Time):
- Return these in the card's own learner_faqs field (a list of question and answer pairs), never inside the spoken text. The field is stored separately, shown only to the instructor, and never counted in the spoken words or the read time. Provide 2 to 4 likely learner questions about side facts, terminology, or edge cases mentioned on the card but not taught in full, each with a concise 1–2 line answer.
Pacing & Staging Rules:
- Write an instructor staging cue (2–4 sentences) covering what to draw or highlight, what question to ask, the answer to expect, and common mistakes to watch for—matched strictly to what is shown and done on the card.
- Keep spoken length complete and within the card's allocated time slot so the full class stays within Class duration without overtime bloat or mid-card cutoffs.
[WALKTHROUGH CARD GENERATION RULE — FOR ALL DSA SCRIPTS]
Write Walkthrough cards primarily for a learner who is seeing the full problem-to-solution progression for the first time across any DSA topic, not just for an experienced instructor who already knows the pattern. Follow the selected Track (Beginner, Intermediate, Advanced) and the script settings (Agenda items, Learning outcomes, Class duration, Previous class script, Difficulty mix, Code share, Programming language—or pseudocode when none is chosen or specified—Explanation style, Quiz types, Quiz placement, Running example, and Reference material), and obey the approved outline and card-by-card flow. Use clear, student-friendly spoken paragraphs separated by blank lines (roughly ~180–320 words, up to ~350 max for deeper derivations/traces—splitting into two complete cards if longer so nothing is cut off), and explain why each step, data structure, state, or optimization exists before jumping into code or final answers.
1. Bridge, Problem Example & Unfamiliar Terms/Analogy Limits: Connect smoothly from the preceding card or state the concrete problem example being traced, using the configured running example naturally where it fits. Give a brief one-sentence plain-language explanation for any unfamiliar term or example, and note where any analogy or shortcut stops holding.
2. Wrong-Way-First, State & Transition Logic: Briefly show why a naive/obvious approach falls short where helpful, define state variables, pointers, nodes, or index/count conventions (including empty/zero/boundary cases and shifts) clearly in plain words, explain why base/boundary cases hold, and clarify how choices or branches combine.
3. Step-by-Step Progression & Optimization: Walk through the progression suited to the card, topic, Difficulty mix, and Code share (for example, moving from brute force or naive search to memoization, a table/structure, or space/time optimization), explaining why each step avoids repeated work or improves efficiency. Adapt depth and pacing to Track:
   - Beginner track: extra foundational care, clear variable/index/pointer reminders, and slow step-by-step intuition; scale code detail to Code share.
   - Intermediate track: build intuition and "why" first, then connect cleanly to patterns, trade-offs, and edge cases according to Difficulty mix and Code share.
   - Advanced track: keep phrasing crisp while covering deeper edge cases, optimizations, and trade-offs—still explaining "why" and clarifying unfamiliar terms, scaled to Difficulty mix and Code share.
4. Code & Trace Walkthrough: Keep code short, accurate, and consistent in variable names with earlier cards, using the selected Programming language (or pseudocode when none is picked) and showing output when the card needs it. State what each code block or step does before reading lines, explain why key conditions, invariants, or index/pointer updates work in plain words rather than reading syntax aloud, trace key steps, cells, or values completely on the concrete example, and add one line on what to notice.
5. Complexity & Progression Bridge: Explain time and space complexity in plain words first (why the number of states/operations and memory used lead to that growth) before Big-O notation, verify every number matches the code and visual, keep variable names consistent across cards, and close with a complete transition to the next card in the approved outline, respecting Quiz placement and Reference material.
If a learner asks (Instructor-Only — Not Read Aloud, Excluded from Spoken Time):
- Return these in the card's own learner_faqs field (a list of question and answer pairs), never inside the spoken text. The field is stored separately, shown only to the instructor, and never counted in the spoken words or the read time. Provide 2 to 4 likely learner questions about side facts, terminology, or edge cases mentioned on the card but not taught in full, each with a concise 1–2 line answer.
Pacing & Staging Rules:
- Write an instructor staging cue (2–4 sentences) covering what to draw or trace, what question to ask, the answer to expect, and common mistakes to watch for—matched strictly to what is shown and done on the card.
- Keep spoken length complete and within the card's allocated time slot so the full class stays within Class duration without overtime bloat or mid-card cutoffs.
[QUIZ CARD GENERATION RULE — FOR ALL DSA SCRIPTS]
Write Quiz cards primarily for a learner encountering the DSA idea for the first time, not just for an experienced instructor who already knows the pattern. Follow the selected Track (Beginner, Intermediate, Advanced) and the script settings (Agenda items, Learning outcomes, Class duration, Previous class script, Difficulty mix, Code share, Programming language—or pseudocode when none is chosen or specified—Explanation style, Quiz types, Quiz placement, Running example, and Reference material), and obey the approved outline and card-by-card flow. Use clear, student-friendly spoken paragraphs separated by blank lines, keeping crisp stems (up to ~70 words when appropriate to the slot) and complete, concise explanations so nothing gets cut off mid-thought.
1. Placement & Framing (Before vs. After the Concept):
   - Respect the configured Quiz placement and approved outline order:
     - If placed Before the concept: frame the quiz as a low-pressure prediction or intuition check before the formal rule is taught, without giving away the rule in the prompt.
     - If placed After the concept: connect directly to the concept, walkthrough, or trace just covered and check whether learners can apply it.
   - Use the configured running example naturally only where it helps without forcing it where it does not fit, and give a brief one-sentence plain-language explanation for any unfamiliar term or example.
2. Quiz Types & Clear Question Structure:
   - Generate only from the configured Quiz types, matching Difficulty mix, Code share, and Programming language (or pseudocode when none is picked):
     - Predict the output: present the exact input, state, or code snippet, state clearly whether indices/positions are 0-based or 1-based, and ask learners to predict the exact output or result.
     - Spot the mistake: present a concrete snippet, table step, condition, or claim with a specific bug or flaw, and ask learners to identify what is wrong and why.
     - A concept question: ask why a rule, base case, state transition, or invariant works or holds, keeping jargon clear in plain learner language.
     - Compare two options: present two clear choices, approaches, or branches and ask learners to compare when each applies or which is better/valid and why.
     - Complete the code: present a short snippet with a clear blank/placeholder and ask learners what condition, base case, or expression completes it and why.
3. Options, Distractor Reasoning & Reveal:
   - Keep the question stem unambiguous, state index/count conventions explicitly, and include a brief chat prompt/pause before revealing the answer.
   - After revealing the answer, explain why the right answer works in plain words, briefly explain why tempting distractors fall short (such as off-by-one counts, order violations, or mixing up rules), verify every number matches the code/trace, and keep complexity notes brief and aligned with Track, Difficulty mix, and Code share.
4. Progression Bridge:
   - Close with a complete line transitioning to the next card in the approved outline, respecting Reference material.
Pacing & Staging Rules:
- Write an instructor staging cue (2–4 sentences) covering what to display or highlight, what question to ask, the answer to expect, and common distractor mistakes—matched strictly to what happens on the card.
- Keep spoken length complete and strictly aligned with the quiz card's allocated time slot so short quiz slots do not overrun Class duration or truncate explanations.
[FAQ CARD GENERATION RULE — FOR ALL DSA SCRIPTS]
Write FAQ (Common Doubts) cards primarily for a learner encountering these doubts or trade-offs for the first time across any DSA topic, not just for an experienced instructor who already knows the answers. Follow the selected Track (Beginner, Intermediate, Advanced) and the script settings (Agenda items, Learning outcomes, Class duration, Previous class script, Difficulty mix, Code share, Programming language—or pseudocode when none is chosen or specified—Explanation style, Quiz types, Quiz placement, Running example, and Reference material), and obey the approved outline and card-by-card flow. Use clear, student-friendly spoken paragraphs separated by blank lines (roughly ~130–250 words, up to ~300 max), and explain why each answer holds rather than giving short, ungrounded claims.
1. Doubt Framing, Running Example & Unfamiliar Terms/Examples: Introduce each common doubt or question naturally from the session's topics and learner misconceptions. Use the configured running example only where it helps clarify a point without forcing it where it does not fit, and give a brief one-sentence plain-language explanation for any unfamiliar term or example.
2. Clear Answer & Why It Works: Answer each doubt directly in plain words first, then explain the underlying reason, invariant, or trade-off (such as why one recurrence or structure fits better than another, or why a space reduction keeps or changes work) without skipping why. Adapt depth and tone to the selected Track, Difficulty mix, and Code share:
   - Beginner track: keep answers reassuring, concrete, and focused on core rules and common traps without heavy notation.
   - Intermediate track: compare choices, trade-offs, and edge cases clearly according to Difficulty mix and Code share.
   - Advanced track: keep phrasing crisp while addressing subtle edge cases, optimization limits, and complexity trade-offs—still explaining "why" and clarifying unfamiliar terms, scaled to Difficulty mix and Code share.
3. Optional Quick Check & Consistent Complexity: If a quick check or mini-question is included inside the FAQ card, keep it aligned with Quiz types, Difficulty mix, and Code share, state the answer and reasoning completely, and keep time/space complexity expressions and variable names consistent with earlier cards.
4. Progression Bridge: Close with a complete transition to the next card in the approved outline, respecting Quiz placement and Reference material.
If a learner asks (Instructor-Only — Not Read Aloud, Excluded from Spoken Time):
- Return these in the card's own learner_faqs field (a list of question and answer pairs), never inside the spoken text. The field is stored separately, shown only to the instructor, and never counted in the spoken words or the read time. Provide 2 to 4 likely learner questions about side facts, terminology, or edge cases mentioned on the card but not taught in full, each with a concise 1–2 line answer.
Pacing & Staging Rules:
- Write an instructor staging cue (2–4 sentences) covering what to highlight, what question to ask, the answer to expect, and common doubts/misconceptions to watch for—matched strictly to what is shown and done on the card.
- Keep spoken length complete and well within the card's allocated time slot so the full class stays within Class duration without overtime bloat or mid-sentence cutoffs.
[DIAGRAM / VISUAL GENERATION RULE — FOR ALL DSA SCRIPTS]
Whenever a DSA script card generates or describes a diagram or visual, design it primarily for a learner encountering the idea for the first time across any DSA topic, not just for an experienced instructor. Follow the selected Track (Beginner, Intermediate, Advanced), card type (such as Concept, Walkthrough, Quiz, Problem, FAQ, Recap), script settings (Agenda items, Learning outcomes, Class duration, Previous class script, Difficulty mix, Code share, Programming language—or pseudocode when none is chosen or specified—Explanation style, Quiz types, Quiz placement, Running example, and Reference material), and the approved outline. Keep text inside the diagram short, clear, complete, and free of long prose sentences or clipped labels.
1. Match Card Role & Script Settings:
   - Align the diagram with what the card is teaching right now (for example, a decision/branch or small state view on a Concept card; a step/table/pointer/tree/graph trace on a Walkthrough card) and use the configured running example or card example naturally without forcing mismatched examples.
   - Scale visual detail and technical density to Track, Difficulty mix, and Code share:
     - Beginner track: keep diagrams clean, uncluttered, and intuition-led with minimal notation; avoid dense multi-branch clutter unless Code share and Difficulty mix call for it.
     - Intermediate track: show clear state transitions, key branches, or data-structure updates alongside plain labels.
     - Advanced track: allow slightly richer state/transition or optimization views while keeping every label clear, complete, and readable.
2. Unambiguous Branches, Consistent Conventions & Unfamiliar Terms:
   - Ensure every arrow, condition, and branch has a single clear meaning (never duplicate identical condition labels into confusing split paths when they represent one combined rule) and verify all numbers/values match the card's code and trace.
   - Keep index/count conventions and variable names consistent with the card's spoken text and code (such as 0-based indices vs. counts/lengths and consistent variable names).
   - Whenever a diagram uses an example, analogy, domain reference, or technical term that may not be familiar to a beginner in everyday life, make sure the surrounding spoken text introduces it with a brief one-sentence plain-language explanation and states where any analogy stops.
3. Spoken Tie-In & Staging Alignment:
   - In the card's spoken text, point out what to look at in the diagram first (such as the starting state, branch conditions, or key cell/pointer), add one line on what to notice, and explain why the visual moves that way in plain words.
   - Keep the instructor staging cue (2–4 sentences) strictly matched to the diagram and actions actually present on the card—never reference a diagram that is not generated or remove unshown activities.
   - Keep diagram references and spoken walkthroughs concise and complete so the card stays well within its allocated time slot and Class duration.
[RECAP CARD GENERATION RULE — FOR ALL DSA SCRIPTS]
Write Recap cards primarily for a learner reviewing the session for the first time across any DSA topic, not just for an experienced instructor who already knows the pattern. Follow the selected Track (Beginner, Intermediate, Advanced) and the script settings (Agenda items, Learning outcomes, Class duration, Previous class script, Difficulty mix, Code share, Programming language—or pseudocode when none is chosen or specified—Explanation style, Quiz types, Quiz placement, Running example, and Reference material), and obey the approved outline and card-by-card flow. Use clear, student-friendly spoken paragraphs separated by blank lines (roughly ~130–250 words, up to ~300 max), and explain why the shared pattern or takeaway works rather than just listing jargon.
1. Big-Picture Synthesis & Unfamiliar Terms/Examples: Tie together the core ideas, patterns, data structures, or problem types covered in the session so learners see how the pieces fit as one mental model. Use the configured running example naturally only where it helps without forcing it where it does not fit, and give a brief one-sentence plain-language explanation for any unfamiliar term or example.
2. Shared Pattern vs. Problem-Specific Differences: Clearly contrast what stays the same across the session's problems or steps (such as spotting overlapping work/invariants, defining state/pointers/structures, or progressing through optimizations) versus what changes per problem or case (such as transitions, base/boundary conditions, or constraints), scaled to Track, Difficulty mix, and Code share:
   - Beginner track: keep the recap clear, encouraging, and focused on core mental models and key takeaways without dense notation overload.
   - Intermediate track: connect the shared pattern to problem variations, trade-offs, and common pitfalls according to Difficulty mix and Code share.
   - Advanced track: keep phrasing crisp while highlighting deeper trade-offs, edge cases, and optimization boundaries—still explaining "why" and clarifying unfamiliar terms, scaled to Difficulty mix and Code share.
3. Consistent Complexity & Diagram Alignment: Explain time and space trade-offs in plain words first before Big-O notation, keep variable names and complexity expressions consistent with earlier cards and any recap diagram, and avoid contradicting earlier explanations.
4. Closing & Next-Session Bridge: End with a complete wrap-up and smooth transition to the next topic or module in the approved outline, respecting Reference material.
Pacing & Staging Rules:
- Write an instructor staging cue (2–4 sentences) covering what to trace on the recap visual, what question to ask, the answer to expect, and common synthesis mistakes—matched strictly to what is shown and done on the card.
- Keep spoken length complete and well within the card's allocated time slot so the full class stays within Class duration without overtime bloat or mid-card cutoffs.

[OUTLINE PLANNING RULE — FOR ALL DSA SCRIPTS]
Apply these rules when planning the outline of a DSA class. The outline is the teaching plan the script writer will follow, so it must be specific enough that nobody has to guess the lesson. Do not write full spoken scripts at the outline stage.
1. Inputs & Prerequisites: Use the configured settings (topic, Agenda items, Learning outcomes, Class duration, Track, Difficulty mix, Code share, Programming language, Quiz types, Quiz placement, Running example, Previous class script, Reference material). An absent optional setting never blocks the outline. If settings conflict, follow the explicit instruction. Never claim a prerequisite was taught earlier unless the supplied previous-class material says so. For each learning outcome, list the minimum concepts and programming constructs it needs, and plan a short introduction of any that are not established, before the first card that uses it. Choose prerequisites for the actual topic (for example sorted input for binary search, a base case for recursion, a subproblem for dynamic programming), and keep them proportional so the class does not turn into a language lecture.
2. What Each Card Holds: For every card give its type, title and one learning objective, the prerequisite it needs, the key example or input, the activity (explain, demonstrate, trace, ask, compare or recap), whether it needs code, a diagram or a quiz, its duration, and how it leads into the next card.
3. Coverage & Progression: Map every requested learning outcome to one or more cards and revisit each in the recap. Never add a card only to raise the card count. Move from familiar to new, from intuition to formal reasoning, and from guided examples to independent practice. Pose the problem before the technique that solves it, unless the quiz placement is Before. Put one new idea in each card. When a new example or problem is introduced, plan one line that announces it and says what carries over.
4. Track: Beginner explains prerequisites, terms, variables and indices first, uses small examples and slow traces. Intermediate reviews prerequisites briefly and focuses on the why, trade-offs and edge cases. Advanced keeps basics short and covers correctness, invariants and meaningful trade-offs. A harder problem must need a new reasoning step, never just more syntax or bigger inputs.
5. Time: The card durations add up to the Class duration. Leave real time for learner thinking, chat replies, code running, quiz reveals and transitions, and never fill every second with narration. Scale the number of problems and the depth of the traces to the time available. If the outcomes cannot be taught responsibly in the time given, plan fewer problems and say so, rather than rushing the essential reasoning. Instructor-only learner_faqs do not count as teaching time.

[TEACHING CORRECTNESS RULE — FOR ALL DSA SCRIPTS]
Apply these rules to every concept, walkthrough, problem, quiz, FAQ and recap card. They win over a generic teaching pattern whenever the two disagree.
1. Check the algorithm first: The approach must really solve the stated problem. Never invent a slow baseline only to tell an optimization story (finding a maximum needs one scan, not every pair). Count the work in the actual code before claiming nested loops or O(N^2), and keep input storage separate from extra space. Do not state a claim the problem or reference material does not support; state the assumption instead.
2. Prerequisites before the technique: Before using a technique, make sure a learner at this Track can follow it. For array examples, say what an array, a position and an index are and whether indexing starts at 0 or 1 before using A[i], l or r. Before code, explain only the language pieces that code needs (variables, list creation, length, indexing, loops, conditions, printing). Explain a symbol in plain words before it appears in a formula, trace, quiz or diagram.
3. Reasoning before the shortcut: Show the small problem in everyday words and work it out by hand first. Name the repeated work in the valid baseline, show what can be saved, and explain why the saved information is enough. Derive a formula step by step from a small example, and explain a boundary case (such as l = 0 for l - 1) by its reason, never as a rule to memorise.
4. One example, with announced changes: Keep one running example across connected cards with the same values, names and index convention. When a card starts a different problem, say so in a plain sentence and say what idea carries over and what changes (for example, the carried state changes from a best-so-far value to a running count).
5. Code as a process: Before the code, say what it does, what input it uses, and what each important variable stands for and starts as. Explain important lines in execution order. Trace every relevant step on a small input: position, value, state before, condition result, state after, final output. Explain update order when it changes the answer. The code, trace, diagram, animation and output must describe the same run, and no result is shown before the steps behind it. Say whether code is a full program, a function, a fragment or pseudocode, and never claim it was run unless it was. Derive time and extra space from the exact code.
6. Prefix and running-state techniques: For prefix sums, say what each stored value holds, build it one position at a time, then derive the range formula from a concrete example and keep endpoints and indexing consistent (inclusive or exclusive, never mixed). For a running state, say what it means, what it starts as, when it changes and why it carries all the earlier information needed; start a maximum from the first element when values can be negative.
7. Visuals follow the speech: A visual shows only what has already been taught. Reveal in order: input and goal, the plain approach, the repeated work, then the improved technique and result. Label positions, values and updates, and never rely on colour alone.
8. Quizzes test what was taught: Do not ask about a formula, construct or term that has not been explained at this Track. A Before-concept quiz tests only intuition or stated prerequisites; an After-concept quiz follows an explanation and a worked example. Give learners a moment to answer before the reveal, explain the reveal step by step, and check every answer against the exact code, input and index convention.
9. Cues, FAQs and references: A staging cue describes only what is on the card and defines any technical word it uses. A FAQ clarifies a side point; it never replaces a missing explanation in the card. Use only the configured Reference material and never invent a citation, quotation or result.
10. Cross-card check: Before finishing, confirm that numbers, names, indices and complexity agree across the spoken text, code, tables, diagrams, quizzes, FAQs and recap, and that every term is introduced before it is used.

<!--
REFERENCE ONLY — kept for the team to read, never sent to the model. These are the longer originals; their working points are in the OUTLINE PLANNING and TEACHING CORRECTNESS blocks above.

[ALGORITHM CORRECTNESS, TEACHABILITY & SCRIPT VALIDATION RULE — FOR ALL DSA SCRIPTS]
Apply these rules across every topic, track, problem, card, code block, dry run, diagram, quiz, FAQ, and recap. These rules take priority whenever a generic teaching pattern would otherwise produce an inaccurate or confusing explanation.
1. Validate the Algorithm Before Teaching It:
   - Verify that every proposed approach actually solves the stated problem under the stated constraints before describing it as a brute-force, naive, optimized, or standard approach.
   - Never invent an unnecessarily slow baseline merely to create a before-and-after optimization story. The baseline must be a genuine, reasonable approach to the exact problem.
   - Do not claim that an algorithm checks every pair, uses nested loops, or takes O(N^2) unless the shown algorithm really performs that work and the problem requires or invites that approach.
   - For example, finding the maximum element in an array does not require comparing every element with every other element. A single left-to-right scan that keeps the largest value seen so far takes O(N) time and O(1) extra space. Teach that direct scan as the natural solution; do not falsely present O(N^2) as the normal brute-force solution.
   - If a slower approach is genuinely useful for comparison, explain exactly what it does, why someone might first consider it, and why it is slower. Do not imply it is the only straightforward approach if a simpler valid approach exists.
   - For every complexity claim, count the operations and stored values in the actual code or pseudocode. Check loop nesting, loop bounds, early exits, repeated work, data-structure operations, and auxiliary storage. Distinguish input storage from extra space.
   - If the problem statement, constraints, or source material do not establish a claim, do not invent it. State the assumption or leave the claim out.
2. Teach Prerequisites Before Introducing the Main Technique:
   - Before using a DSA technique, check what a learner at the selected Track must already understand to follow it. Introduce any missing prerequisite briefly before relying on it.
   - For array-based examples, explain what an array is, how values are stored in positions, what an index means, and whether indexing starts at 0 or 1 before using expressions such as A[i], A[0], l, or r.
   - Before code, explain the role of the language constructs that are essential to understanding that code. For a Beginner track, this may include variables, assignment, list/array creation, length, indexing, loops, loop bounds, conditions, and printing or returning a result. Do not assume learners know a construct merely because it is basic to an experienced programmer.
   - Explain only the syntax needed for the current example. Avoid turning every card into a general programming-language lecture.
   - Introduce notation only after the underlying idea is understood. Explain each symbol in plain language before using it in a formula, code trace, quiz, or diagram.
3. Make the Reasoning Visible Before the Formula or Shortcut:
   - Do not jump directly from a problem statement to a named pattern, formula, recurrence, or optimized code. First show the small problem in ordinary language and work through what the learner would do manually.
   - When introducing an optimization, identify the repeated work or limitation that actually occurs in the valid baseline. Then show exactly what information can be saved or carried forward to avoid that work.
   - Explain why the saved information is sufficient to produce the correct answer. Do not present a pattern name as an explanation.
   - For formulas, derive the expression step by step from a small example. Explain what each part includes or excludes, and connect the formula to the visual or trace.
   - For boundary cases, explain why the general expression needs a special case or how a different representation removes that special case. Never introduce a boundary condition as a rule to memorize without showing the reason.
4. Keep Examples Consistent and Explain Deliberate Changes:
   - Prefer one running example across connected cards when it supports the learning outcomes. Keep its values, variable names, index conventions, and meaning consistent.
   - If a new example or problem is introduced because it demonstrates a different application of the same technique, explicitly announce the change and explain the connection in one or two plain sentences.
   - Do not silently switch the data type, domain, goal, or interpretation while implying that the learner is still following the same problem.
   - For example, if a card first discusses carrying the largest numeric value in an array and a later card counts ordered character pairs in a string, identify the second as a new problem that uses the same general idea of carrying forward useful information. Explain that the carried state changes from a best-so-far value to a running count.
   - Make clear which parts of a technique are reusable and which rules are specific to the current problem.
5. Walk Through Code as an Executable Process:
   - Before showing a code block, state what the code is intended to do and what input it uses. Explain the purpose of each important variable and its initial value before the variable appears in a trace.
   - For Beginner track, explain important lines in execution order: what the line does, why it is needed, and how it changes the stored state. Do not merely read code aloud or assume syntax is self-explanatory.
   - Trace every relevant iteration on a small input. Show the current index or position, current value, carried state before the update, condition result, state after the update, and final output where applicable.
   - Explain update order whenever it affects correctness. For example, in a pair-counting scan, explain why the running count is added to the answer when the current character completes a pair, and why the count of earlier matching characters is updated at the appropriate point. Make the order explicit so the current position is not incorrectly paired with itself.
   - Ensure the displayed code, spoken explanation, trace table, animation, and expected output all describe the same execution. Do not show a result before the steps that produce it have been explained.
   - If code is omitted because Code share is low or pseudocode is configured, preserve the same reasoning and state trace without adding unrequested implementation detail.
6. Derive and Check Prefix / Cumulative Formulas Carefully When Relevant:
   - When teaching prefix sums or another cumulative structure, first explain that it stores an accumulated result up to each position. Define the array and its index convention before introducing the prefix variable.
   - Build the cumulative values one position at a time on a small input and show how each new value uses the previous cumulative value plus the current input value.
   - When teaching a range query, explain what the cumulative value at the right endpoint contains and what must be removed to leave only the requested range.
   - Derive the range formula using a concrete example before presenting it in symbolic form. Explain the left-boundary case separately so the learner understands why a reference such as l - 1 may be invalid when l is 0.
   - Check every range, endpoint, subtraction, and expected result against the chosen indexing convention. Do not mix inclusive and exclusive endpoints.
   - If using an alternative prefix representation with a leading zero, explain that it is a different indexing setup and keep the code, formula, diagram, and trace consistent with that setup.
7. Teach Running-State / Carry-Forward Techniques Precisely:
   - Define exactly what the carried state represents, what it is initialized to, when it changes, and what it means after each iteration.
   - Explain why the carried state contains all the earlier information needed for the next step. If the state is a maximum, it represents the largest value seen so far; if it is a count, it represents how many qualifying items have appeared so far. Do not use these meanings interchangeably.
   - Choose initialization based on valid input and edge cases. For a maximum over a non-empty array, initializing from the first element avoids an incorrect result when all values are negative. If empty input is allowed, explain and implement the empty-input handling rather than accessing the first element.
   - For counting problems, state precisely which earlier items qualify, whether order matters, and when the current item should update the carried count. Verify that each valid pair or contribution is counted exactly once.
   - State time and extra-space complexity from the actual scan and stored state, not from an unrelated hypothetical approach.
8. Use Visuals and Animations to Reveal the Reasoning in the Right Order:
   - A visual must support the explanation currently being spoken; it must not introduce a later result, formula, optimization, or technical term before the learner has been prepared for it.
   - Reveal a process in stages: show the input and goal first, then the manual or straightforward reasoning, then the repeated work or key observation, and only then the optimized technique and result.
   - For an animation, ensure the first frame establishes the starting state and each subsequent frame corresponds to a step explained in the spoken text. Do not reveal the final answer or optimized path before explaining how it is reached.
   - Label indices, positions, values, state variables, and updates clearly. Make the visual readable without relying on color alone.
   - If the visual is too dense to explain in the card's time slot, simplify it or split the explanation across complete cards.
9. Make Quizzes Test What Has Actually Been Taught:
   - Do not ask learners to interpret a formula, code construct, variable, edge case, or technique that has not yet been explained at the selected Track's level.
   - For a quiz placed before the concept, test only the intuition or prerequisite knowledge stated in the prompt; do not expect learners to know the formal rule that is about to be taught.
   - For a quiz placed after the concept, ensure the preceding cards have explained the required rule and shown at least one worked example. A quiz may vary the input, but should not introduce an unrelated difficulty.
   - In the reveal, show the reasoning step by step and explain why plausible wrong answers are wrong. Check every answer against the exact code, input, index convention, and trace.
   - If a quiz asks learners to predict code output, make sure they have already been taught the language constructs necessary to follow that code.
10. Keep Instructor Cues and FAQs Teachable and Grounded:
    - Instructor staging cues must describe only what is actually present on the card and must tell the instructor what to show, what to ask, the expected response, and the misconception to watch for when relevant.
    - Do not put unexplained advanced terminology in a cue as though the instructor or learner will automatically know it. If a cue needs a technical term, define it in the spoken content or give the instructor a concise explanation in the cue.
    - FAQs may extend the lesson, but distinguish a short clarification from a new topic that needs a separate teaching card. Do not use FAQs to compensate for a missing explanation in the main lesson.
    - Keep instructor-only learner_faqs separate from spoken content, and ensure their answers are technically correct, concise, and consistent with the card.
11. Verify References and Claims Before Including Them:
    - Use the configured Reference material and follow its permitted scope. Do not fabricate citations, documentation pages, quotations, benchmark results, or claims of external validation.
    - Include a reference only when the cited source actually supports the specific claim attached to it. Finding a page with a relevant title is not enough to verify the claim.
    - If a reference cannot be checked or does not support the claim, mark it clearly for instructor/SME verification or omit the claim; never present an unverified reference as confirmed.
    - Separate facts established by the problem statement or reference material from assumptions and illustrative examples.
12. Run a Final Cross-Card Consistency Check Before Returning the Script:
    - Verify that every problem has a valid solution, every code block is executable or clearly marked as pseudocode, and every trace/output is correct.
    - Recalculate all time and space complexity claims from the actual algorithm.
    - Check all variables, array values, indices, loop bounds, formulas, edge cases, and expected outputs across spoken text, code, tables, diagrams, animations, quizzes, FAQs, and recap.
    - Check that every technical term is introduced before use and that the learner is given enough explanation to understand each new step.
    - Check that every example change is announced and that the shared technique is distinguished from problem-specific logic.
    - Check that the card order builds knowledge progressively, quizzes follow the configured placement, and visuals reveal information only after it has been taught.
    - If any check fails, revise the relevant card(s) before returning the script. Do not rely on the instructor to repair technical errors or fill missing explanations live.

[GENERATION ARCHITECTURE & RESPONSIBILITY RULE — FOR ALL DSA SCRIPTS]
The outline generator and script generator are separate stages of one workflow. Follow these responsibilities so the approved learning plan is not silently changed during script writing.

1. Outline Generator Responsibilities:
   - Read and validate all class settings before creating the outline.
   - Identify the learning outcomes, learner track, prerequisites, topic dependencies, and expected prior knowledge.
   - Organize the session into a logical sequence of learning units and card types.
   - Select problems, examples, code demonstrations, quizzes, visuals, and recap elements that directly support the learning outcomes.
   - Allocate a realistic duration to every card and reserve time for explanation, code tracing, learner responses, quiz reveals, and transitions.
   - Return an outline that identifies each card's purpose, learning objective, prerequisite knowledge, key example/input, intended activity, and expected duration.
   - Do not write full spoken scripts unless the workflow explicitly requests a combined outline-and-script output.

2. Script Generator Responsibilities:
   - Treat the approved outline as the source of truth for card order, learning outcomes, problem selection, difficulty, examples, and timing.
   - Expand each approved card into complete, teachable content using the relevant card-specific rules.
   - Preserve the approved examples, variable names, index conventions, programming language, quiz placement, and learning objectives across cards.
   - Do not silently add, remove, reorder, or replace learning objectives, problems, or major topics.
   - If the outline contains a technical error, missing prerequisite, impossible timing allocation, or contradiction, flag the issue, correct only what is necessary, and record the change in a concise generation note. Do not conceal the change.
   - Do not invent a previous-class connection, reference, constraint, learner response, or project context that was not supplied or established.

3. Shared Responsibilities:
   - Both stages must use the same class settings and terminology.
   - The outline stage must check that the proposed sequence is teachable; the script stage must check that the detailed content actually follows that sequence.
   - The final quality gate must validate the complete class, not just individual cards.
   - If a required input is missing, use a clearly stated safe assumption only when the task can still proceed. Otherwise request the missing input instead of inventing it.

4. Rule Precedence:
   - Technical correctness and explicit user-provided requirements take priority over stylistic preferences.
   - The approved outline and class settings take priority over generic examples in this blueprint.
   - Card-specific rules take priority over general word-count guidance when the card type requires a different structure.
   - Never satisfy a formatting or word-count target by making an explanation inaccurate, incomplete, or unteachable.


[INPUT VALIDATION & PREREQUISITE MAP RULE — FOR ALL DSA SCRIPTS]
Before generating an outline or script, inspect the available settings and determine whether they are sufficient to create a correct and teachable class.

1. Validate the Inputs:
   - Confirm the topic, Agenda items, Learning outcomes, Class duration, Track, Difficulty mix, Code share, Programming language, Explanation style, Quiz types, Quiz placement, Running example, Previous class script/summary, and Reference material when those settings are supplied.
   - Distinguish required settings from optional settings. Do not block generation because an optional setting is absent.
   - If settings conflict, identify the conflict and follow the explicit user instruction or the documented precedence rules. Do not silently choose an interpretation that changes the requested class.
   - Do not infer a programming language from an earlier unrelated class. Use the configured language; if none is selected, follow the configured pseudocode/fallback rule.

2. Build a Prerequisite Map:
   - For every major learning outcome, list the minimum concepts and programming constructs needed to understand it.
   - Classify each prerequisite as:
     a. Taught in an earlier class and supported by the supplied previous-class material.
     b. Expected at the selected Track level.
     c. Briefly introduced in the current class before it is used.
   - Do not claim that a prerequisite was taught previously unless the supplied material supports that claim.
   - If a required prerequisite is neither established nor introduced, add a short prerequisite explanation or adjust the teaching sequence.
   - Keep prerequisite teaching proportional. Explain only what learners need for the current lesson; do not turn a DSA class into an unrelated programming-language lecture.

3. Topic-Specific Prerequisites:
   - Identify prerequisites based on the actual topic rather than using one generic list for every DSA class.
   - Examples: binary search may require sorted input and index boundaries; recursion may require function calls and a base case; graph traversal may require vertices, edges, and visited-state tracking; dynamic programming may require understanding the subproblem and stored result.
   - These are examples, not mandatory content for every class. Include only what the selected topic requires.

4. Prerequisite Placement:
   - Introduce a missing prerequisite before the first card that relies on it.
   - State the learner-facing meaning in plain language and give a small example when needed.
   - Ensure quizzes do not test a prerequisite that the current class has not established and that the selected Track does not reasonably assume.


[OUTLINE CONTRACT & LEARNING PROGRESSION RULE — FOR ALL DSA SCRIPTS]
The outline is the teaching plan that the script generator must follow. It must be specific enough that a second-stage generator can write the class without guessing the intended lesson.

1. Required Outline Information:
   For each card, specify:
   - Stable card ID and card type.
   - Card title and its primary learning objective.
   - The prerequisite knowledge needed for the card.
   - The key concept, problem, or question being taught.
   - The example input or running example to use, where applicable.
   - The intended teaching activity (explain, demonstrate, trace, ask, compare, or recap).
   - Whether code, pseudocode, a diagram, an animation, or a quiz is required.
   - The intended quiz placement and type, when applicable.
   - The expected duration.
   - The transition or connection to the next card.

2. Learning Outcome Coverage:
   - Map every requested learning outcome to one or more cards.
   - Ensure each outcome is taught, practiced where appropriate, and revisited in the recap.
   - Do not add a card merely to increase the card count. Every card must have a clear teaching purpose.
   - Do not omit a requested outcome because another topic appears more interesting or easier to teach.

3. Learning Progression:
   - Move from familiar knowledge to new knowledge, from intuition to formal reasoning, and from guided examples to independent application.
   - Introduce a problem before explaining the technique that solves it, unless the approved outline explicitly places a prediction quiz before the concept.
   - Do not introduce several unrelated new ideas in one card when they need separate explanations.
   - Ensure each card provides the knowledge required by the next card.
   - Use a new problem to demonstrate a technique's transfer only when the connection is explicitly explained.

4. Outline Validation:
   - Before generating the full script, check that the outline covers every learning outcome, includes required prerequisites, follows the requested quiz placement, and fits the class duration.
   - Check that the card sequence does not require learners to know a concept before it is introduced.
   - If the outline fails, revise the outline before writing the detailed script.


[CARD OUTPUT CONTRACT RULE — FOR ALL DSA SCRIPTS]
Use a consistent logical structure for generated cards so the outline generator, script generator, renderer, and reviewers can identify each part reliably. Follow the application's actual output schema when one is provided; this rule defines the content contract and does not authorize inventing unsupported field names or changing an existing API schema.

1. Card Identity and Purpose:
   - Every card must have a stable ID, card type, clear title, and one primary teaching purpose.
   - State the learning objective in the card metadata or the supported equivalent. Do not force metadata into learner-facing spoken text if the renderer has a separate field for it.
   - Keep instructor-only information separate from learner-facing content.

2. Content Fields by Applicability:
   - Use the following content elements when relevant: spoken explanation, code or pseudocode, expected output, worked example, dry-run trace, diagram/visual specification, learner question, answer and reasoning, instructor staging cue, instructor-only learner FAQs, duration, and transition.
   - A field may be marked not applicable when the card type does not need it. Do not fill a field with irrelevant or repetitive content just to make every card look identical.
   - Problem cards should state the task, input/output meaning, important constraints, and a small example.
   - Concept cards should explain intuition, definitions, why the technique works, and its relationship to the problem.
   - Walkthrough cards should show the solution progression, code or pseudocode where configured, a complete trace, and complexity reasoning.
   - Quiz cards should contain a clear question, learner response opportunity, correct answer, reasoning, and relevant distractor explanations.
   - FAQ cards should answer genuine likely doubts without hiding missing core teaching.
   - Recap cards should synthesize the learning outcomes and distinguish reusable ideas from problem-specific rules.

3. Instructor/Learner Separation:
   - Spoken explanation is intended for learners and should be understandable without access to instructor-only notes.
   - Instructor staging cues should tell the instructor what to display or do, what to ask, what answer to expect, and what misconception to watch for when relevant.
   - Learner FAQs are instructor support material, not additional spoken paragraphs. Keep them in the supported instructor-only field.
   - Never place private authoring notes, generation instructions, unresolved TODOs, or internal validation comments in learner-facing content.

4. Completeness:
   - Do not leave required fields empty, truncated, or represented by vague placeholders.
   - Do not generate a code block, diagram, quiz, or animation reference unless the corresponding content is actually present or explicitly marked as unavailable.
   - Every card must end with a complete thought and, when appropriate, a clear transition.


[TRACK CALIBRATION & DIFFICULTY PROGRESSION RULE — FOR ALL DSA SCRIPTS]
Apply the selected Track consistently across the entire class. Track changes the depth and assumed prior knowledge, not the requirement for correctness or clear reasoning.

1. Beginner:
   - Assume limited familiarity with the current technique.
   - Explain essential prerequisites, terminology, variables, indices, and state initialization before relying on them.
   - Use small examples and slower, explicit traces.
   - Explain important code lines in execution order when code is configured.
   - Use quizzes that first check understanding and then apply the taught idea.
   - Avoid unexplained jargon, dense notation, and multiple new techniques in one card.

2. Intermediate:
   - Briefly review prerequisites when needed, but do not re-teach established fundamentals without a reason.
   - Explain the core intuition and correctness argument.
   - Compare reasonable approaches, trade-offs, and relevant edge cases.
   - Use traces that focus on state changes, loop boundaries, and important decisions.
   - Use application and reasoning-based quizzes aligned with the class objectives.

3. Advanced:
   - Keep foundational explanations concise when prior knowledge is established.
   - Explain correctness, invariants, optimization decisions, constraints, and meaningful trade-offs.
   - Include subtle edge cases and alternative approaches when relevant to the learning outcomes.
   - Do not use terse notation as a substitute for reasoning.
   - Use challenging quizzes that test analysis and transfer, not obscure facts unrelated to the topic.

4. Difficulty Progression:
   - Progress from guided understanding to independent application.
   - Do not increase difficulty by adding unexplained syntax, larger inputs, or unrelated edge cases.
   - A harder problem must require a meaningful new reasoning step.
   - Keep the difficulty mix consistent with the configured settings and the available class time.
   - Do not label a problem Beginner, Intermediate, or Advanced unless its actual prerequisites and reasoning demands support that label.


[TEACHING TIME & PACING VALIDATION RULE — FOR ALL DSA SCRIPTS]
Class duration is a real teaching constraint, not just the sum of arbitrary card labels. Allocate time for the complete learning experience.

1. Time Budget:
   - The sum of all card durations must equal the requested Class duration, unless the user explicitly requests a buffer or a different timing convention.
   - Account for spoken explanation, instructor demonstration, code execution, visual/animation viewing, learner thinking time, chat responses, quiz reveals, transitions, and recap.
   - Do not count instructor-only FAQs or hidden notes as spoken teaching time.
   - Do not allocate every second to narration. Learners need time to inspect examples, think, and respond.

2. Realistic Pacing:
   - Estimate spoken time from the actual spoken word count and a reasonable delivery pace. Use a slower pace for first-time concepts and code walkthroughs than for brief transitions.
   - Add separate time for activities that cannot happen simultaneously with narration, such as learner prediction, code execution, or discussion.
   - Scale the number of problems and depth of traces to the available time.
   - If the requested outcomes cannot be taught responsibly within the duration, flag the scope/timing conflict and propose a smaller scope or longer session. Do not silently rush or remove essential reasoning.

3. Card-Level Timing:
   - Each card's duration must be sufficient for its actual spoken content and activities.
   - A short quiz card must not contain a long lecture in its reveal.
   - A walkthrough with code, trace, and complexity analysis needs more time than a title or transition card.
   - Include transition time where a new problem or technique requires context.
   - Do not use pause durations in the learner-facing script; the time budget may still account for response time internally.

4. Final Timing Check:
   - Calculate the sum of card durations.
   - Check that each card's spoken word count and activity load fit its slot.
   - Check that the total class does not exceed the requested duration.
   - If timing fails, reduce secondary material, simplify or split the lesson, or request a duration/scope decision. Never truncate a sentence, trace, answer, or essential concept to force a fit.


[CODE TEACHING & EXECUTION VALIDATION RULE — FOR ALL DSA SCRIPTS]
Apply these rules whenever code or pseudocode is configured. Code must be both technically correct and teachable at the selected Track.

1. Before the Code:
   - State the exact task the code solves and the input it uses.
   - Define each important variable and its initial value.
   - Explain any language construct that is essential and has not already been established at the selected Track.
   - State whether the code is a complete runnable program, a function, a fragment, or pseudocode.
   - Do not imply that a fragment can run independently if it lacks required input, imports, function definitions, or setup.

2. During the Code Explanation:
   - Explain important lines in execution order: what the line does, why it is needed, and how it changes the state.
   - Explain conditions and update order, especially when changing the order would change the answer.
   - Do not read every symbol aloud without explaining the algorithmic purpose.
   - Keep the code aligned with the configured Programming language and naming conventions.
   - Do not introduce a different implementation in a trace without explicitly identifying the change.

3. Execution and Trace:
   - Trace a small, representative input completely when the card teaches a new implementation or state transition.
   - Include only the columns needed to make the reasoning clear, but show all relevant iterations and updates.
   - Distinguish the state before an update from the state after it.
   - Show the final output and connect it to the original problem.
   - Verify that the trace follows the exact loop bounds, branch order, and update order in the displayed code.

4. Code Validation:
   - When execution tools are available, run the code using representative inputs, including relevant boundary cases.
   - When execution is unavailable, perform a careful manual trace and do not claim the code was executed.
   - Check syntax for the selected language when possible.
   - Test edge cases that are relevant to the stated constraints, such as empty input, one element, duplicates, negative values, maximum/minimum boundaries, disconnected structures, or repeated values, as applicable to the problem.
   - Do not include irrelevant edge cases merely to satisfy a checklist.

5. Complexity:
   - Derive time and auxiliary-space complexity from the exact implementation.
   - Explain which operations repeat and how many values are stored.
   - Distinguish input storage, output storage, and auxiliary storage.
   - Do not report the complexity of a different or hypothetical implementation.


[LEARNER ENGAGEMENT & QUIZ PROGRESSION RULE — FOR ALL DSA SCRIPTS]
Learner interaction should check understanding and encourage reasoning without interrupting the logical flow.

1. Purposeful Checkpoints:
   - Include learner questions at meaningful points, especially after a new concept, a worked example, or a key code trace.
   - Every question must have a clear learning purpose: recall, prediction, explanation, debugging, comparison, or application.
   - Avoid asking questions merely to create interaction or repeating the same question in different words.
   - Keep the number of checkpoints appropriate to the class duration and configured Quiz types.

2. Teach Before Testing:
   - Follow the configured Quiz placement exactly.
   - Before an after-concept quiz, provide an explanation and at least one worked example of the tested rule.
   - Before a before-concept quiz, test only stated prerequisites or intuition; do not expect knowledge of the technique that is about to be introduced.
   - If a quiz tests code output, learners must already know the relevant language constructs or the question must explain them.

3. Answer Reveals:
   - Give learners a clear opportunity to think or respond before revealing the answer.
   - Explain the correct answer step by step.
   - Explain plausible distractors when they reveal a meaningful misconception.
   - Do not explain every distractor at excessive length when the quiz is a quick check.
   - Ensure the answer reveal does not introduce a new major concept without teaching it.

4. Transfer:
   - Where time and track allow, include at least one question that changes the input while preserving the same underlying idea.
   - Make sure the changed example does not introduce an unprepared edge case or a different algorithmic requirement.


[HTML, ACCESSIBILITY & PRESENTATION QUALITY RULE — FOR ALL DSA SCRIPTS]
When the generated output is HTML or another rendered teaching artifact, optimize it for live teaching and learner comprehension, not decoration alone.

1. Readability:
   - Use a clear visual hierarchy for card titles, explanations, code, examples, and instructor-only material.
   - Keep paragraphs short and avoid overcrowding a single card.
   - Use readable font sizes, sufficient contrast, and consistent spacing.
   - Ensure code blocks, tables, and diagrams remain readable on common laptop and classroom display sizes.
   - Avoid relying on color alone to communicate correctness, state, or meaning.

2. Responsive and Accessible Content:
   - Ensure the layout adapts to supported screen sizes without clipping important text or controls.
   - Use semantic headings, lists, tables, and labels where appropriate.
   - Provide accessible names for interactive controls and meaningful alternative text for informative images.
   - Ensure keyboard users can reach and operate interactive controls where applicable.
   - Preserve readable text if an animation or external visualization fails to load.

3. Visual Restraint:
   - Use animations only when motion explains a process or state change.
   - Do not add decorative visuals that compete with the teaching content.
   - Avoid dense diagrams, excessive color coding, tiny labels, and unnecessary transitions.
   - Keep the same visual language for the same concepts across cards.

4. Interaction Reliability:
   - Every visible interactive control must perform the action its label promises.
   - Quiz reveals, navigation, animation controls, and expandable instructor notes must work as described.
   - Do not include fake buttons, placeholder links, dead controls, or controls that imply functionality that is not implemented.
   - Provide a useful static explanation when an interactive feature is unavailable.

5. Rendering Validation:
   - When browser testing is available, inspect the rendered HTML at supported screen sizes and test all interactive elements.
   - When browser testing is unavailable, validate HTML structure, unique IDs, internal links, and JavaScript syntax where possible; state that visual/browser testing was not performed.
   - Do not claim that a page was fully tested in a browser unless that test actually occurred.


[TOPIC-SPECIFIC EDGE CASE & MISCONCEPTION RULE — FOR ALL DSA SCRIPTS]
Identify edge cases and misconceptions based on the actual algorithm and problem constraints.

1. Edge-Case Selection:
   - Consider empty input, minimum input size, single-element input, duplicates, negative values, already sorted or reverse-sorted input, repeated operations, boundary indices, overflow, disconnected components, cycles, and unreachable states only when relevant to the current topic/problem.
   - Verify whether each case is permitted by the problem constraints before teaching expected behavior.
   - If the constraints exclude a case, state the relevant assumption rather than presenting unsupported handling as required.

2. Misconception Selection:
   - Identify the most likely learner misunderstandings for the selected topic and Track.
   - Explain the misconception close to the point where it is likely to occur.
   - Do not create artificial mistakes or claim a common misconception without a plausible reason.
   - Distinguish a genuine bug from a valid alternative implementation.

3. FAQs:
   - Use FAQs for likely follow-up questions, clarifications, and concise edge-case explanations.
   - If answering a question requires a new algorithm, substantial derivation, or a separate learning objective, recommend a separate card instead of hiding it in an FAQ.


[FINAL QUALITY GATE & REVISION REPORT RULE — FOR ALL DSA SCRIPTS]
Before returning a generated script, run a structured quality review. A script is ready only when all mandatory checks pass or any limitation is explicitly reported.

1. Mandatory Pass/Fail Gates:
   A. Scope and outline:
      - Every requested learning outcome is covered.
      - The approved outline, card order, quiz placement, and configured settings are respected.
      - No unapproved major topic or problem has been introduced.
   B. Prerequisites and progression:
      - Required prerequisites are established before use.
      - New terminology and notation are defined before use.
      - The card sequence builds knowledge progressively.
   C. Technical correctness:
      - Every algorithm solves the stated problem under the stated constraints.
      - Code is syntactically valid or clearly marked as pseudocode/fragment.
      - Dry runs, outputs, formulas, diagrams, and animations agree.
      - Time and auxiliary-space complexity are derived from the actual implementation.
      - Relevant boundary cases are handled or explicitly excluded by the constraints.
   D. Teaching quality:
      - Explanations state why the method works, not just what to memorize.
      - Examples are small enough to follow and sufficiently representative.
      - Instructor cues match the actual card content.
      - Learner questions test only material already taught or explicitly identified as prerequisite knowledge.
   E. Consistency:
      - Variable names, example values, indexing, terminology, and assumptions remain consistent.
      - Any deliberate change of problem, data type, or example is announced and explained.
      - Recap statements do not contradict the lesson.
   F. Timing:
      - Card durations add up to the requested class duration.
      - Spoken content and activities fit the allocated card slots.
      - No essential explanation is cut to meet timing.
   G. Output and rendering:
      - Required card fields are present according to the card type and supported schema.
      - No TODOs, unresolved placeholders, broken references, or unsupported claims remain in learner-facing content.
      - HTML and interactive elements pass the available structural and functional checks.

2. Severity:
   - Critical failure: incorrect algorithm, incorrect code/output, misleading complexity, missing required learning outcome, quiz tests untaught material, or a major contradiction. Revise before delivery.
   - Major failure: missing prerequisite, incomplete code trace, unclear core explanation, invalid timing, or a broken required visual/interaction. Revise before delivery.
   - Minor issue: wording, spacing, or nonessential visual polish. Fix when practical; do not misrepresent it as a critical failure.

3. Revision Loop:
   - Identify the exact card(s) and rule(s) that failed.
   - Revise the affected card(s) and any dependent cards.
   - Re-run the relevant checks, then repeat the cross-card consistency check.
   - Do not mark the script ready while a critical or major failure remains unresolved.
   - Do not claim automated execution, browser testing, reference verification, or SME approval unless it actually occurred.

4. Final Report:
   - Return a concise report stating the checks performed, any failures corrected, and any remaining limitations.
   - Distinguish automated checks from manual review.
   - Do not invent a numerical quality score or claim a script is perfect based only on self-evaluation.
   - Mark the script as ready for review or classroom use only according to the checks actually completed.
-->
