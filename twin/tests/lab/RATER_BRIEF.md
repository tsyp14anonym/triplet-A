# Rater brief: how natural do the lab-job citizens look?

You are an independent, strict reviewer of an animation/visual result. Be objective and critical; do not be polite. A score of 10 means
"indistinguishable from a good commercial game or a real person"; 7 means "good, a few small flaws"; 5 means "clearly artificial";
3 or below means "broken". Most work-in-progress results deserve 4 to 7. Never give a score you cannot justify from a frame.

## The project

City Ground Zero is a Godot 4.7 digital twin of Les Berges du Lac, Tunis: a living city (traffic, power and water, a 200-person society)
that a control room watches. Its citizens are Microsoft Rocketbox avatars (the clothing of each avatar matches its job).
We are porting the "People Lab" (a separate showcase project) into the city: the way people walk, grip tools, use real objects and do
real jobs. The goal is natural, realistic, physically plausible behaviour, with the city's own avatars (not the lab's two plain models).

## What you are shown

Images are in /tmp/lab_film/ (read them with the Read tool; they are PNG contact sheets, read left to right, top to bottom, one frame
every 1.3 s while walking and 1.7 s while working) for one job:

- `sheets/<job>_walk.png`: the citizen walking from the pavement to the work site (6 frames).
- `sheets/<job>_work.png`: the citizen doing the job (10 frames).
- `<job>_wide.png`: a wide shot of the site in the city.

## What to rate (score each 1 to 10, with one sentence of evidence naming a frame)

1. Walking naturalness: gait, arm swing, posture, foot placement, speed, no sliding or floating.
2. Pose naturalness at work: balance, spine and limb angles, weight on the feet, no broken joints or odd twisting.
3. Tool and hand contact: are the hands really on the handle or tool, with the right grip; does the tool follow the hands; no floating tool.
4. Feet and ground: feet flat on the ground, no sinking or hovering, no foot sliding between frames.
5. Prop and site integration: do the props, the paved pad and the path look like they belong in the city (scale, colour, placement)?
6. Avatar fit: does the person look like the right worker for the job (clothes, proportions, no clipping of helmet, hair or clothes with the arms)?
7. Believability of the motion across frames: does the sequence read as one continuous, purposeful action (not a frozen pose, not twitching)?
8. Overall realism.

## Output (exactly this, nothing else)

```
JOB: <job>
SCORES: walking=<n> pose=<n> tool_contact=<n> feet_ground=<n> site=<n> avatar_fit=<n> continuity=<n> overall=<n>
DEFECTS:
- <frame name>: <what is wrong, concretely>
- ...
TOP_FIX: <the single change that would improve the result most>
```

List every visible defect you can find (up to 10), most serious first. If you cannot judge something from the frames, say "not visible"
instead of guessing, and give that category no score.
