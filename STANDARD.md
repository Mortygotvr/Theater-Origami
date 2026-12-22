# Drawing a 2D avatar for Theater

Draw your character in layers, name the layers as below, and the Blender
add-on Theater Origami turns the drawing into an avatar that moves with your face.
You don't rig anything: the names say what each part is.

**Quickest start:** in Blender, the sidebar's *Theater Origami* tab → **Save
Template…**. You get a PSD with every layer already named and in order. Draw
in it, save, then **Make 2D Avatar…** and **Export GLB**. In Theater Puppet,
pick the GLB and, under it, the avatar script `cartoon_2d.rhai`.

## What you can draw in

| Program | Save as |
|---|---|
| Clip Studio Paint, Krita, Photoshop, Affinity, Procreate, GIMP | **PSD** |
| Inkscape | **SVG** (layers made with *Layer → Add Layer*) |
| Anything else | a **folder of PNGs**, one per layer, all the canvas' size, numbered back to front: `01_hair_back.png`, `02_body.png`… A sub-folder is a folder of layers. |

## The rules

1. **One part, one layer** (or one folder: a folder is flattened into one
   part, as your program shows it: opacity, clipping masks and layer masks
   are kept).
2. **Order is depth.** Bottom of the layer list is furthest back. Keep the
   template's order unless you know why.
3. **Draw the character facing you, standing**, arms down or a little out.
4. **Draw each part whole**, a little past where it's covered (the hair under
   the bangs, the neck under the chin): parts slide over each other when the
   head turns.
5. **Left and right are the character's own:** `arm_L` is the arm on the
   right of your picture. If you leave `_L`/`_R` off, the side is found from
   where the part is.
6. Names are not fussy about case or spaces: `Hair Back`, `hair_back` and
   `hair-back` are the same. Anything after the name is fine too:
   `hair_front_shading` is a hair_front.
7. A layer whose name starts with `_` or `#`, or called `guide`, `sketch`,
   `reference`, `background`, is left out. Hidden layers are left out too
   (except the drawings of a state, below).

## The names

**Head** (moves with the head, bends as it turns)

| Name | What |
|---|---|
| `hair_back` | the hair behind the head |
| `face` | the face's skin. Needed: the head is placed from it |
| `eye_white` | the whites of the eyes (both, or `eye_white_L`, `_R`) |
| `iris_L`, `iris_R` | the irises: they follow where you look. Draw them a bit smaller than the white, so they can move |
| `eye_L`, `eye_R` | the eye lines, lashes and lids, **as states** (below) |
| `brow_L`, `brow_R` | the eyebrows |
| `nose`, `ear_L`, `ear_R` | |
| `mouth` | **as states** (below) |
| `blush` | the blush: shows when you smile |
| `hair_front` (or `bangs`) | the bangs and the hair in front |
| `hat`, `glasses`, `horn`, `halo`, `head_…` | anything worn on the head |

**Body**

| Name | What |
|---|---|
| `neck` | |
| `body` (or `torso`, `chest`, `shirt`, `body_…`) | the chest and the clothes on it |
| `hips` (or `skirt`, `pants`, `shorts`, `belt`) | |
| `arm_L`, `arm_R` | the whole arm, shoulder to fingertips (or the arm without the hand, and `hand_L`, `hand_R`) |
| `leg_L`, `leg_R` | the whole leg (or with `foot_L`, `foot_R` / `shoe_…`) |

A bust (no legs, no arms) is fine: leave those layers empty.

**Things that swing** (each gets its own spring bones)

| Name | What |
|---|---|
| `hair_tail_L`, `hair_tail_R` (or `twintail`, `ponytail`, `braid`) | hair that hangs |
| `hair_lock_L`, `hair_lock_R` (or `sidelock`) | the locks beside the face |
| `tail` | an animal tail, from the hips |
| `ribbon`, `ear_long` | |
| `spring_<anything>` | anything else that should swing |

**Marks**

| Name | What |
|---|---|
| `mark` | cartoon marks beside the head, **as states**: `angry`, `angry2` (a second, smaller one: it pulses between the two), `sweat`, `heart`, and `none` (empty) |

Any other name is kept and follows what it's drawn on (the head if it's on
the face, else the body); the report in Blender's Text editor ('Theater Origami report') lists them.

## States: drawn mouths and eyes

A **folder** named `mouth`, `eye_L`, `eye_R`, `eyes` (both eyes on one
layer), `brow_L`/`brow_R` or `mark` holds **one layer per state**, each a
whole drawing of that state. Keep only one showing while you draw; hidden
ones are still used.

| Folder | States (draw the ones you want; missing ones use the nearest) |
|---|---|
| `mouth` | `closed` (shown at rest), `half`, `open`, `o`, `smile`, `frown` |
| `eye_L`, `eye_R`, `eyes` | `open` (at rest), `half`, `closed`, `happy` (^ ^) |
| `mark` | `none`, `angry`, `angry2`, `sweat`, `heart` |

For the eyes: draw the white and the iris on their own layers, under the
face, and cut the eye's opening out of the face. The eye states go above the
face: `open` is the lash line, `half` and `closed` also cover the eye with
skin.

A state of any other part works too: a folder named `<part>_states`.

## What you get

In Blender (look at it, fix anything before Export GLB):
- each part a flat picture, in its place and depth;
- a skeleton placed from your drawing (Mixamo names, as every Theater avatar),
  the parts weighted to it;
- spring bones in hair, tails and ribbons;
- the head's bend shapes (`headTurnLeft`, `headTurnRight`, `headTurnUp`,
  `headTurnDown`): the drawing bends round the head as it turns;
- the states as tiles (`mouth_open`, `eye_L_closed`, `mark_heart`…).

In Theater Puppet, with the avatar script `cartoon_2d.rhai` under the GLB:
the bends, the drawn mouth and eyes, the irises following your gaze, a hop
when you talk, a stretch when surprised, the blush and the marks with your
mood, and an optional "on twos" held look. Open the script to change any of
it: it reloads while the avatar runs.
