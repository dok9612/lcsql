# Mastery: what the app means by knowing something

This note sets the app's model of knowing against published research. It describes the model as built:
blocks/grades.py, blocks/engine.py (`_apply`, `_blame`), blocks/mastery.py, blocks/climb.py and blocks/roadmap.py
(`_done`). "The calibration" is the project's own analysis of the owner's history, data/work/calibration.md.
Numbers in brackets point to the references at the end. Checked 2026-11-28.

## What the app means by knowing something

To know a proposition here is to use it on your own, on a problem that does not name it, and still be able to do so
later. The app keeps three separate words for how far you are.

- **Standing** says how your recent solves went: `unseen`, `weak`, `shaky` or `solid`, from a score p between 0 and
  1. Blocks and propositions both have one. It goes up and down.
- **The climb** says what you have shown about a proposition: six rungs, Unseen, Met, Guided, Solo, Firm, Mastered.
  A rung is never taken back. Current trouble shows as a flag (`slipped`, `due`), not as a lost rung.
- **Done** is the path's rule: a block is done when it is solid, or when you last solved each problem the path
  recommends for it on your own. It decides what is open on the map, the path and the milestones.

Why apart. Performance during practice is a poor guide to learning: some conditions raise practice scores and lower
later retention and transfer, and others do the reverse [44, 46]. One number also mixes how much is known with how
sure we are of it; mastery rules are clearer with the two apart [39]. The standing answers "how have you done on it
lately". The climb answers "what kinds of evidence exist": a solve without help, a solve after a break, a solve on a
different problem. Done answers a practical question: is there more to do here before moving on.

### How the standing is computed

**Evidence for a block.** A pass gives the problem's primary block 1.0, each block it requires 0.5 (or each direct
`needs` prerequisite 0.25 when it lists none), times the grade's credit; a hinted pass never counts as proof. A fail
gives -1.0: all of it to the block you confirmed it came from, else shared by the problem's own blocks (primary and
required) in proportion to 1 - p, so the least known takes most. Wider suspects are shown for you to confirm; they
carry no evidence until you do.

**Evidence for a proposition.** Each solve of a problem that turns on it gives the grade's credit, times 1.0 when the
proposition is in the problem's primary block and 0.5 otherwise. A fail gives -1.0, split equally among the problem's
propositions (or those of a confirmed block, or all to the one an AI explanation named in a confirmed block).

**The estimate.** Newest first, each row keeps 0.8 of its weight for every clean solve's worth of newer evidence, so
a small row ages older ones only a little; rows with the same time stamp do not age each other. Time alone changes
nothing. With P the weighted sum of passes and N of fails, p = (1 + P) / (2 + P + N): a success rate that starts
from one imagined pass and one imagined fail. `solid` needs p >= 0.70 and two independent solves (a block's on its
own problems, a proposition's anywhere in its record); `weak` is p < 0.45; the rest is `shaky`.

What that gives, all on the primary block (from the calibration's table): one clean solve, 0.67, shaky. Two clean
solves, 0.74, solid. One clean and one hinted solve, 0.70, shaky (one proof only). One fail, 0.33, weak, and it stays
weak until you solve something. A fail followed by four clean solves, 0.74, solid. The most p can reach is about 0.86.

How it compares. Bayesian knowledge tracing (BKT) updates the probability that a skill is known at each opportunity
[10] and usually declares mastery at 0.95 [39]: a probability of a known state, not a success rate, so not
comparable with 0.70, and meaningful only when the data fit BKT [39]. Logistic models such as performance factors
analysis weigh counts of successes and failures [38, 39]. A plain moving average does about as well for mastery
decisions; the data and the threshold matter more than the model [40]. Weighting attempts by their order predicted
best in tutor data [15]; counting the order in units of evidence is the project's own variant.

What the calibration found. 79% of the owner's record is Anki reviews whose dates a scheduler chose. Once the kind
of record is known, no block estimate adds information (cross-validated log loss moves by less than 0.002), and the
problem's difficulty alone predicts better. So the record cannot choose between estimators or tune 0.70 and 0.45.
The rule rests on properties checked by arithmetic: time never raises a weak block; one clean and one hinted solve
is not solid, two independent solves are; the standing never contradicts `due`; small rows do not push out direct
evidence. Read p as a score, not as the chance of solving the next problem.

## The grades and what each proves

One sitting on one problem ends in one grade. Failures before a solve in the same sitting (within 3 hours) are part
of that solve. A second accept within 3 hours is the same sitting and adds nothing. Repeated failures within 30
minutes count once. A failed test run (not a submission) is a fail only if no solve follows, and it never makes a
solve `self_fixed`. This matches how tutors score: one opportunity per problem, judged once [36, 47].

| Grade | What happened | Credit | What it proves |
|---|---|---|---|
| `clean` | From scratch, accepted at the first submission, no help | 1.0 | You can use the propositions unaided |
| `self_fixed` | No help; a wrong submission first, which you found and fixed | 0.8 | The same, but you needed the judge to see one mistake |
| `hint` | Accepted after a hint: a cue, a trap, a proposition, LeetCode's hint, an AI nudge | 0.4 | You can finish with support, not that you can start |
| `fail` | Wrong at the end, given up, or written from a solution | -1.0 | A gap somewhere in the problem's propositions |

A grade other than clean can name what was missing: the idea, the code, a boundary case, a misread, or time.

What the research says. Knowledge tracing and performance factors analysis score the first attempt only, and a
hinted question as wrong [47]. In ASSISTments data, partial credit predicted the next problem better than that,
small penalties for extra attempts fit best, and the hint penalty made little difference [36]; the ASSISTments rule
gives 0.8 for a right answer within two attempts, 0.7 after one hint that is not the answer, 0 once the answer was
shown [35]. So `self_fixed` at 0.8 is supported, `fail` after a solution is what every model does, and `hint` at
0.4 is a cautious middle. A hinted pass is evidence but never proof: support helps early, but finishing with it is
not doing it alone [20, 42]. The calibration kept the weights; its hints are mostly Anki's Hard button and it has 8
self-fixed sittings, so it could not test them.

## The rungs

Two things show learning past Solo, and neither waits for the other. **Kept**: an independent solve (clean or
self-fixed) at least 7 days after the solve before it in the record, of any grade; the same problem counts.
**Carried**: independent solves of at least two different problems, at least one of them not plain. A problem is
plain for a proposition when its primary block is the proposition's block and its tier is `learn`. A proposition
whose problems cannot show carrying (fewer than two, or none not plain) can climb only to Firm. A block's rung is
the highest one that at least half of its testable propositions have reached; its floor is the lowest.

**0 Unseen** (no problem on it tried yet) shows nothing. **1 Met** (tried, but not solved yet, not even with a hint)
shows you have tried; an error followed by feedback, and a look at the reasoning behind it, helps learning [31].

**2 Guided.** Test: solved with a hint. It shows you can finish with support. Worked examples help most early and
problem solving later, so support should fade [42]; what helps a novice can hinder a more experienced learner [17];
how much help to give is an open trade-off [20]. Help in view gives a feeling of knowing that leaves with it [4, 23].

**3 Solo.** Test: solved on your own, clean or with a mistake you fixed yourself. It shows you can bring the idea up
from the problem. Producing an answer from memory builds more lasting knowledge than seeing it again (the testing
effect) [12, 43].

**4 Firm.** Test: Solo, and kept or carried. Kept shows it held: a test a week later is a common measure of lasting
learning [6, 43], and recall falls with the time since last practice [34, 45], so the gap counts from the solve
before. Carried shows the idea came from the problem's structure, not its surface: novices sort problems by surface,
experts by principle [9]; comparing two examples often yields a schema that transfers, one rarely does [16]; good
teaching uses several examples per type, in varied formats [1]. Retention and transfer are separate aims [44, 46].

**5 Mastered.** Test: both, kept and carried. It shows the idea held and carried over. Carried is near transfer
(same language, same kind of task), not far transfer [2]. Kept rests on one retest; relearning had large effects on
long-term retention, and the schedule recommended from that work relearns each item three times [41].

## The flags and the next step

**Slipped**: rung 3 or higher, and a fail or a hint in the record has not been cleared. Only a solve on your own
clears it, and not a same-day redo: another problem, or the same one at least a day after every slip on it. A redo
right after a miss may only replay the answer you just saw [37]; a delayed retrieval helps more than an immediate
one [18]. The flag leaves the rung alone, in line with the difference between learning and performance [46].

**Due**: rung 3 or higher, and the review date has passed: 14 days after your newest solve on your own, doubled for
each spaced solve in the record, up to 180 days. Spaced practice and practice testing were the only two of ten study
techniques rated high utility [12]. Schedulers grow the interval too: half-life regression grows the half-life with
each practice [45]; schedulers fitted to review logs plan reviews to cut their cost [48]; FSRS, in Anki, aims each
review at a target recall, 90% by default [49]. The best gap grows with how long the knowledge must last [7]: about
20 to 40% of a one-week horizon, 5 to 10% of a one-year one [8]. In one study expanding gaps did not help long-term
retention and a real delay is what mattered [18], so doubling mainly saves reviews.

**The next step.** If slipped: the problem it slipped on, or another one on it the same day. Below Solo: a problem
not yet solved on your own. At Solo: a different problem toward carried; if it cannot carry, wait 7 days after the
newest solve, then solve one again toward kept. At Firm: whichever is missing. At the top: nothing unless due.
Within a choice: fresh first; plain first toward Solo, not plain first toward carried; then tier learn, practice,
cold; own block first; least recently tried. A block offers a slipped proposition's step, else its weakest one's.

- **Weakest first.** Mastery learning brings each unit to a criterion before moving on; across 108 evaluations it
  raised exam results, most for weaker students, at some cost in time [27]. The `needs` links keep the choice at the
  learner's edge; learners left alone also start with what is nearly known [32], which inside a block is close.
- **Fresh before repeated.** A re-solve can be recall of a remembered answer. Transfer from retrieval practice is
  real (d = 0.40 overall, smaller after bias correction) but weakest to rearranged items and untested material [37].
- **Plain before varied.** A difficulty helps only when the learner can meet it [3]. Deliberate practice is effortful
  activity designed to improve performance [13], though in education it explained about 4% of performance [30].

**Done.** A block is done when it is solid, or when each learn and practice problem the path recommends for it was
last solved on your own. It is open when it is not done and all it needs is done; a milestone is reached when its
blocks and the earlier ones are done. The first half is a mastery criterion [27]. The second lets the path move on
when the standing is held down by failures on harder problems traced back to it, worked off further up the path.

## Where the model simplifies or departs from the research

1. **Blame among propositions is still equal.** Blocks share a fail by 1 - p; propositions split it equally. In
   tutors, lowering every skill equally after an error made problem selection thrash: about a third of the problems
   assigned in one data set may have been unnecessary [22]. Weakest-first selection makes this worse. Departure.
2. **A seen solution can still earn a rung.** A solve of a problem whose solution you read on an earlier day counts
   for Solo, kept and carried. Kept may use the same problem. Such a solve may show memory of that answer [37].
3. **Mastered can come from two solves.** A first solve on your own, then a second one on a not-plain problem 7 days
   later, is kept and carried at once. Research on relearning points to several spaced sessions [41].
4. **Carried is a proxy.** "Not plain" does not check that the cue really differs, and it is near transfer only [2].
   In its favour: a test works best when it asks for the processing practice used [33], and LeetCode is the target.
5. **Little evidence per rung.** In tutors, accuracy grows about 2.5 points per opportunity from about 65% [21];
   three right in a row predicted the next problem, five a transfer question better [19]. A LeetCode solve is many
   steps, so it says more than one tutor step, but two solves is thin.
6. **p is a score, not a probability.** In the calibration the independent re-solve rate stayed between 0.38 and
   0.53 at every p, and difficulty predicted better. In tutor data, partial credit and problem difficulty predicted
   the next problem about as well as knowledge tracing [35]. The standing has no difficulty term.
7. **A block's standing never fades.** Time acts only through the propositions' `due`, so a block solid a year ago
   shows solid. Recall falls with time [34, 45]; the calibration saw none at block level within a month.
8. **Done can run ahead of the standing.** Its second half marks a block done while it is shaky or weak. That is a
   deliberate choice for the path, not a judgment that the block is known.
9. **Judgment calls.** No study fixes 0.70, 0.45, the 0.8 weight, the credits, 7, 14 and 180 days or the one-day slip
   gap. Thresholds matter more than the model [40], and the calibration could not tune them on this record.
10. **Self-grading.** People, the least skilled most, overrate their performance [26]; overconfidence makes them stop
    studying too soon [11]; agreement with a teacher is better in advanced courses [14]; standards reduce overrating
    [29] and the skill can be trained [25]. The app defines each grade and derives it from the log, but a raised grade
    is not checked. The miss list is the app's own, not validated, and does not change the evidence [31].

## What I would change

**Applied since the first version of this note:** the 7-day gap counts from the solve before it; the review interval
starts at 14 days and doubles with each spaced solve, up to 180; a slip clears only on another problem or a day
later; `solid` needs two independent solves; the standing weighs evidence by order, with no calendar fading; a
block's share of a fail follows 1 - p, and only confirmed blocks take blame beyond the problem's own.

**Still open, most important first. Recommendations only; none is applied.**

1. **Share a proposition's blame by weakness too.** Give each proposition (1 - p) divided by the sum of (1 - p) over
   the problem's propositions, as blocks already do. Reason: equal blame caused thrashing in tutors [22].
2. **Make Mastered need two spaced solves** (kept twice), so two solves can no longer make it. Reason: each
   relearning session added to long-term retention, and the recommended schedule has three [41].
3. **Do not let a seen solution earn a rung.** If an earlier attempt on a problem used `solution`, a later solve of
   it counts for the standing but not for Solo, kept or carried. Reason: same-item retests show memory of the answer
   [37]; the slip rule already applies this idea for one day.
4. **Grade against the propositions.** When grading, list the problem's propositions and ask which ones you had
   without help; store that per proposition. Reason: with middle school students, checking against idea units cut
   overrating more than showing the whole answer, which itself cut credit given to wrong answers from 73% to 44% [29].
   Raising a derived `hint` or `fail` to an independent grade should ask for a one-line reason [11, 26].
5. **A hint that names a proposition gives it no credit.** That proposition gets 0 from the solve; the others keep
   0.4. Reason: knowledge tracing scores a hinted step as wrong [47]; partial credit fits the rest [35, 36].
6. **Interleave confusable blocks.** On the way to carried, prefer a not-plain problem from a block linked by
   `relates`. Reason: interleaving helps most when categories are similar (g = 0.42 overall, 0.34 for mathematics
   tasks) [5], and it works though it feels less effective [24].
7. **Run the calibration again on real sittings.** At about 300 sittings in the app, mostly first attempts, repeat
   it without Anki reviews and with difficulty as a covariate, then set 0.70, 0.45 and 0.8 to what predicts best.
   Reason: thresholds matter more than the model [40]; difficulty gave the clearest signal, here and in [35].
8. **Let a block show when its propositions are due,** for example when half of its testable ones are. Reason:
   recall falls with time [34, 45], and model-chosen review beat a fixed schedule [28]. (Half is a judgment call.)

## How to read your climb

Each proposition climbs six rungs: Unseen, Met, Guided, Solo, Firm, Mastered. A rung records what you have shown,
and it is never taken away. Met means you have tried it. Guided means you solved a problem on it with a hint. Solo
means you solved one on your own: clean, or after fixing your own mistake. Firm means you showed it once more, in one
of two ways: it held (you solved it on your own 7 days or more after you last worked on it), or it carried over (you
solved a second problem on your own, one with a less plain cue). Mastered means you have shown both. When a
proposition has no second problem with a less plain cue, Firm is its top. The standing (weak, shaky, solid) is a
separate word: it says how your recent solves went, and it can go down. Slipped means a try needed a hint or did not
work; a solve on your own clears it, on another problem or on the same one a day or more later. Due means its review
date has passed: the first review comes 14 days after a solve on your own, and each solve after a break of 7 days or
more doubles the wait, up to 180 days. The next problem offered is the one that takes your weakest proposition up a
rung. A hint is fine when you are stuck, but only a solve without one moves you to Solo and beyond.

## References

1. Atkinson, R. K., Derry, S. J., Renkl, A., & Wortham, D. (2000). Learning from examples: Instructional principles from the worked examples research. *Review of Educational Research*, 70(2), 181-214. https://doi.org/10.3102/00346543070002181
2. Barnett, S. M., & Ceci, S. J. (2002). When and where do we apply what we learn? A taxonomy for far transfer. *Psychological Bulletin*, 128(4), 612-637. https://doi.org/10.1037/0033-2909.128.4.612
3. Bjork, R. A., & Bjork, E. L. (2020). Desirable difficulties in theory and practice. *Journal of Applied Research in Memory and Cognition*, 9(4), 475-479. https://doi.org/10.1016/j.jarmac.2020.09.003
4. Bjork, R. A., Dunlosky, J., & Kornell, N. (2013). Self-regulated learning: Beliefs, techniques, and illusions. *Annual Review of Psychology*, 64, 417-444. https://doi.org/10.1146/annurev-psych-113011-143823
5. Brunmair, M., & Richter, T. (2019). Similarity matters: A meta-analysis of interleaved learning and its moderators. *Psychological Bulletin*, 145(11), 1029-1052. https://doi.org/10.1037/bul0000209
6. Butler, A. C. (2010). Repeated testing produces superior transfer of learning relative to repeated studying. *Journal of Experimental Psychology: Learning, Memory, and Cognition*, 36(5), 1118-1133. https://doi.org/10.1037/a0019902
7. Cepeda, N. J., Pashler, H., Vul, E., Wixted, J. T., & Rohrer, D. (2006). Distributed practice in verbal recall tasks: A review and quantitative synthesis. *Psychological Bulletin*, 132(3), 354-380. https://doi.org/10.1037/0033-2909.132.3.354
8. Cepeda, N. J., Vul, E., Rohrer, D., Wixted, J. T., & Pashler, H. (2008). Spacing effects in learning: A temporal ridgeline of optimal retention. *Psychological Science*, 19(11), 1095-1102. https://doi.org/10.1111/j.1467-9280.2008.02209.x
9. Chi, M. T. H., Feltovich, P. J., & Glaser, R. (1981). Categorization and representation of physics problems by experts and novices. *Cognitive Science*, 5(2), 121-152. https://doi.org/10.1207/s15516709cog0502_2
10. Corbett, A. T., & Anderson, J. R. (1995). Knowledge tracing: Modeling the acquisition of procedural knowledge. *User Modeling and User-Adapted Interaction*, 4(4), 253-278. https://doi.org/10.1007/BF01099821
11. Dunlosky, J., & Rawson, K. A. (2012). Overconfidence produces underachievement: Inaccurate self evaluations undermine students' learning and retention. *Learning and Instruction*, 22(4), 271-280. https://doi.org/10.1016/j.learninstruc.2011.08.003
12. Dunlosky, J., Rawson, K. A., Marsh, E. J., Nathan, M. J., & Willingham, D. T. (2013). Improving students' learning with effective learning techniques. *Psychological Science in the Public Interest*, 14(1), 4-58. https://doi.org/10.1177/1529100612453266
13. Ericsson, K. A., Krampe, R. T., & Tesch-Römer, C. (1993). The role of deliberate practice in the acquisition of expert performance. *Psychological Review*, 100(3), 363-406. https://doi.org/10.1037/0033-295X.100.3.363
14. Falchikov, N., & Boud, D. (1989). Student self-assessment in higher education: A meta-analysis. *Review of Educational Research*, 59(4), 395-430. https://doi.org/10.3102/00346543059004395
15. Galyardt, A., & Goldin, I. (2015). Move your lamp post: Recent data reflects learner knowledge better than older data. *Journal of Educational Data Mining*, 7(2), 83-108. https://jedm.educationaldatamining.org/index.php/JEDM/article/view/100 (the journal lists DOI 10.5281/zenodo.3554671)
16. Gick, M. L., & Holyoak, K. J. (1983). Schema induction and analogical transfer. *Cognitive Psychology*, 15(1), 1-38. https://doi.org/10.1016/0010-0285(83)90002-6
17. Kalyuga, S., Ayres, P., Chandler, P., & Sweller, J. (2003). The expertise reversal effect. *Educational Psychologist*, 38(1), 23-31. https://doi.org/10.1207/S15326985EP3801_4
18. Karpicke, J. D., & Roediger, H. L. (2007). Expanding retrieval practice promotes short-term retention, but equally spaced retrieval enhances long-term retention. *Journal of Experimental Psychology: Learning, Memory, and Cognition*, 33(4), 704-719. https://doi.org/10.1037/0278-7393.33.4.704
19. Kelly, K., Wang, Y., Thompson, T., & Heffernan, N. (2015). Defining mastery: Knowledge tracing versus N-consecutive correct responses. *Proceedings of the 8th International Conference on Educational Data Mining*, 630-631. https://www.educationaldatamining.org/EDM2015/proceedings/poster630-631.pdf
20. Koedinger, K. R., & Aleven, V. (2007). Exploring the assistance dilemma in experiments with Cognitive Tutors. *Educational Psychology Review*, 19(3), 239-264. https://doi.org/10.1007/s10648-007-9049-0
21. Koedinger, K. R., Carvalho, P. F., Liu, R., & McLaughlin, E. A. (2023). An astonishing regularity in student learning rate. *Proceedings of the National Academy of Sciences*, 120(13), e2221311120. https://doi.org/10.1073/pnas.2221311120
22. Koedinger, K. R., Pavlik, P. I., Stamper, J., Nixon, T., & Ritter, S. (2011). Avoiding problem selection thrashing with conjunctive knowledge tracing. *Proceedings of the 4th International Conference on Educational Data Mining*, 91-100. https://digitalcommons.memphis.edu/facpubs/7461
23. Koriat, A., & Bjork, R. A. (2005). Illusions of competence in monitoring one's knowledge during study. *Journal of Experimental Psychology: Learning, Memory, and Cognition*, 31(2), 187-194. https://doi.org/10.1037/0278-7393.31.2.187
24. Kornell, N., & Bjork, R. A. (2008). Learning concepts and categories: Is spacing the "enemy of induction"? *Psychological Science*, 19(6), 585-592. https://doi.org/10.1111/j.1467-9280.2008.02127.x
25. Kostons, D., van Gog, T., & Paas, F. (2012). Training self-assessment and task-selection skills: A cognitive approach to improving self-regulated learning. *Learning and Instruction*, 22(2), 121-132. https://doi.org/10.1016/j.learninstruc.2011.08.004
26. Kruger, J., & Dunning, D. (1999). Unskilled and unaware of it: How difficulties in recognizing one's own incompetence lead to inflated self-assessments. *Journal of Personality and Social Psychology*, 77(6), 1121-1134. https://doi.org/10.1037/0022-3514.77.6.1121
27. Kulik, C.-L. C., Kulik, J. A., & Bangert-Drowns, R. L. (1990). Effectiveness of mastery learning programs: A meta-analysis. *Review of Educational Research*, 60(2), 265-299. https://doi.org/10.3102/00346543060002265
28. Lindsey, R. V., Shroyer, J. D., Pashler, H., & Mozer, M. C. (2014). Improving students' long-term knowledge retention through personalized review. *Psychological Science*, 25(3), 639-647. https://doi.org/10.1177/0956797613504302
29. Lipko, A. R., Dunlosky, J., Hartwig, M. K., Rawson, K. A., Swan, K., & Cook, D. (2009). Using standards to improve middle school students' accuracy at evaluating the quality of their recall. *Journal of Experimental Psychology: Applied*, 15(4), 307-318. https://doi.org/10.1037/a0017599
30. Macnamara, B. N., Hambrick, D. Z., & Oswald, F. L. (2014). Deliberate practice and performance in music, games, sports, education, and professions: A meta-analysis. *Psychological Science*, 25(8), 1608-1618. https://doi.org/10.1177/0956797614535810
31. Metcalfe, J. (2017). Learning from errors. *Annual Review of Psychology*, 68, 465-489. https://doi.org/10.1146/annurev-psych-010416-044022
32. Metcalfe, J., & Kornell, N. (2005). A Region of Proximal Learning model of study time allocation. *Journal of Memory and Language*, 52(4), 463-477. https://doi.org/10.1016/j.jml.2004.12.001
33. Morris, C. D., Bransford, J. D., & Franks, J. J. (1977). Levels of processing versus transfer appropriate processing. *Journal of Verbal Learning and Verbal Behavior*, 16(5), 519-533. https://doi.org/10.1016/S0022-5371(77)80016-9
34. Murre, J. M. J., & Dros, J. (2015). Replication and analysis of Ebbinghaus' forgetting curve. *PLOS ONE*, 10(7), e0120644. https://doi.org/10.1371/journal.pone.0120644
35. Ostrow, K., Donnelly, C., Adjei, S., & Heffernan, N. (2015). Improving student modeling through partial credit and problem difficulty. *Proceedings of the Second ACM Conference on Learning @ Scale*, 11-20. https://doi.org/10.1145/2724660.2724667
36. Ostrow, K., Donnelly, C., & Heffernan, N. (2015). Optimizing partial credit algorithms to predict student performance. *Proceedings of the 8th International Conference on Educational Data Mining*, 404-407. https://www.educationaldatamining.org/EDM2015/proceedings/short404-407.pdf
37. Pan, S. C., & Rickard, T. C. (2018). Transfer of test-enhanced learning: Meta-analytic review and synthesis. *Psychological Bulletin*, 144(7), 710-756. https://doi.org/10.1037/bul0000151
38. Pavlik, P. I., Cen, H., & Koedinger, K. R. (2009). Performance Factors Analysis: A new alternative to knowledge tracing. *Artificial Intelligence in Education (AIED 2009)*, Frontiers in Artificial Intelligence and Applications 200, 531-538. https://doi.org/10.3233/978-1-60750-028-5-531
39. Pelánek, R. (2018). Conceptual issues in mastery criteria: Differentiating uncertainty and degrees of knowledge. *Artificial Intelligence in Education (AIED 2018)*, Lecture Notes in Computer Science, 450-461. https://doi.org/10.1007/978-3-319-93843-1_33
40. Pelánek, R., & Řihák, J. (2017). Experimental analysis of mastery learning criteria. *Proceedings of the 25th Conference on User Modeling, Adaptation and Personalization (UMAP 2017)*, 156-163. https://doi.org/10.1145/3079628.3079667
41. Rawson, K. A., & Dunlosky, J. (2011). Optimizing schedules of retrieval practice for durable and efficient learning: How much is enough? *Journal of Experimental Psychology: General*, 140(3), 283-302. https://doi.org/10.1037/a0023956
42. Renkl, A., & Atkinson, R. K. (2003). Structuring the transition from example study to problem solving in cognitive skill acquisition: A cognitive load perspective. *Educational Psychologist*, 38(1), 15-22. https://doi.org/10.1207/S15326985EP3801_3
43. Roediger, H. L., & Karpicke, J. D. (2006). Test-enhanced learning: Taking memory tests improves long-term retention. *Psychological Science*, 17(3), 249-255. https://doi.org/10.1111/j.1467-9280.2006.01693.x
44. Schmidt, R. A., & Bjork, R. A. (1992). New conceptualizations of practice: Common principles in three paradigms suggest new concepts for training. *Psychological Science*, 3(4), 207-218. https://doi.org/10.1111/j.1467-9280.1992.tb00029.x
45. Settles, B., & Meeder, B. (2016). A trainable spaced repetition model for language learning. *Proceedings of the 54th Annual Meeting of the Association for Computational Linguistics*, 1848-1858. https://doi.org/10.18653/v1/P16-1174
46. Soderstrom, N. C., & Bjork, R. A. (2015). Learning versus performance: An integrative review. *Perspectives on Psychological Science*, 10(2), 176-199. https://doi.org/10.1177/1745691615569000
47. Wang, Y., & Heffernan, N. T. (2011). The "Assistance" Model: Leveraging how many hints and attempts a student needs. *Proceedings of the 24th International FLAIRS Conference*. https://web.cs.wpi.edu/~nth/pubs_and_grants/papers/2011/FLAIRS/Wang-24_ITS_draftv8.pdf
48. Ye, J., Su, J., & Cao, Y. (2022). A stochastic shortest path algorithm for optimizing spaced repetition scheduling. *Proceedings of the 28th ACM SIGKDD Conference on Knowledge Discovery and Data Mining*, 4381-4390. https://doi.org/10.1145/3534678.3539081
49. Anki Manual (n.d.). Deck options: FSRS and desired retention (default 90%). Accessed 2026-11-28. https://docs.ankiweb.net/deck-options.html
