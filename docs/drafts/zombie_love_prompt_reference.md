# Zombie love: reference prompt and first adaptation (draft)

Kept for reference while the film is rebuilt from scratch (2026-10-06).

## Adaptation decided so far

- Roles swapped: **Markos** takes the woman's role (pistol, tears, opens his arms); **Nuara** takes the man's role (zombie in the kitchen, healthy in the memories). Every action stays with its role (e.g. Markos kisses the top of Nuara's head at sunset).
- Markos wears his **Boca Juniors outfit** (navy and yellow jersey, bucket hat, black shorts) in every shot, kitchen and memories.
- Photos: `C:\Users\agus_\OneDrive\Imágenes\personajes_tipy\markos.png`, `...\nuara.jpg`. Infected Nuara reference (Qwen edit of her photo: milky eyes, ashen skin, dirt, scratches): `E:\repo\h3-studio\backend\data\videos\zombie-love-markos-nuara-f8b89404\characters\386be3e207df4ab18f3fdd9decf34aa6_img_67fb799892504901a384b7b6349d1735.png`. Text alone kept her healthy.
- One shot per clip (no cuts inside a clip; H3 adds stray cuts/openers otherwise). H3 needs >= 124 frames (5.2 s) per clip, so each shot is generated at 124 frames and cut to its length in the edit.
- First attempts: h3-studio videos "Zombie love - Markos & Nuara" (4 clips with in-clip cuts) and "Zombie love - shots" (14 single shots, edit in `scratchpad/zombie/edit.py`, draft `Downloads/zombie_love/zombie_love_SHOTS_DRAFT_512x288.mp4`).

### 14-shot plan used in the first single-shot attempt (edit length)

1. Close-up: Markos aims, tearful (1.7 s) · 2. Over his shoulder: infected Nuara by the counter (1.5) · 3. Close-up: her lip lifts, teeth show (1.4) · 4. Tight close-up: a tear, his lip trembles (1.3) · 5. Medium: lowers the pistol, opens his arms (3.2) · 6. Close-up: she lunges at the lens (0.9) · 7. Side view: eyes closed, she runs into his arms (1.4) · 8. Field: embrace and fall into the grass (2.6) · 9. Close-up: Nuara smiling, his hand on her cheek (1.9) · 10. Close-up: Markos smiling up (1.8) · 11. The grass-stem laugh (2.0) · 12. Running hand in hand (2.6) · 13. Sunset, head on shoulder, kiss on her hair (2.8) · 14. Final very wide (2.6).

## Original prompt (as found online)

PROMPT:

Create a 30-second, horizontal widescreen, ultra-realistic live-action short film at 24 fps about a woman confronting the man she loves after he has become a zombie.

She aims a pistol at him, struggles with the decision, then lowers the weapon and opens her arms. He rushes into her, and their physical contact cuts directly into an embrace from their happy past.

The opening confrontation lasts approximately eleven seconds. The remaining time shows their relationship through several intimate memories, ending with them together at sunset.

CHARACTERS

WOMAN: A woman around 30 with expressive brown eyes, brown hair loosely tied back, natural skin texture, and a recognizable, emotionally expressive face.

In the present, she wears a worn olive-green jacket, a dark-green scarf, and dark trousers. Her face looks exhausted. Her eyes are reddened and wet, with visible tears on her cheeks.

She holds a black pistol in her RIGHT hand, initially supported by her LEFT hand.

In the memories, she has the SAME face and hair colour, with cleaner, more relaxed styling. She wears a light cream blouse and dark trousers. Her expressions are warm and spontaneous.

MAN: A man around 30 with short dark hair, light beard stubble, and a clearly recognizable face.

In the present, he has cloudy pale eyes, an unhealthy grey complexion, dirt and superficial marks across his face, dishevelled hair, and an aggressive expression. He wears a worn dark-grey short-sleeved shirt and dark trousers.

In the memories, he has the SAME facial structure, hairstyle, and beard, with healthy skin and normal eyes. He wears a pale-blue shirt and dark trousers.

Preserve both identities across the present and the memories. The healthy man must immediately register as the same person seen in the kitchen.

PRESENT-DAY LOCATION

A neglected kitchen in an old house: stained pale walls, worn wooden cupboards, open shelves, scattered household utensils, a sink, and a large weathered window.

The woman stands near the entrance. The man stands several steps opposite her near the kitchen counter.

Establish their positions through matching eyelines and a shot over the woman's shoulder.

In the side view used immediately before the memory transition, the woman is on SCREEN LEFT and the man approaches from SCREEN RIGHT.

VISUAL LANGUAGE

Use cinematic live-action photography with realistic skin, restrained performances, shallow depth of field in close-ups, and controlled, subtle camera movement.

Present-day scenes have muted olive, grey, and brown tones. Window daylight illuminates the faces unevenly, leaving believable shadows in the room. Tears catch small highlights.

The memories take place on a grassy hillside in late-afternoon and sunset light. Tall golden grass moves in the breeze, with distant rolling hills and a wide sky.

Warm backlighting outlines their hair and shoulders. Faces remain readable, with natural skin texture, soft background blur, and occasional gentle sunlight flare.

The shift from the dim kitchen to the open, sunlit field is immediate and emotionally clear.

Use deliberate cuts between faces, shared actions, and wider views. Give each expression enough time to register.

00:00–00:01.7 — THE WOMAN AIMS

Open immediately on a close-up of the woman aiming the pistol toward the man just outside the frame.

Her extended hands and pistol occupy the soft foreground. Focus rests on her tearful eyes.

Her brows tighten. Her lips press together as she struggles to maintain her aim.

00:01.7–00:03 — REVEAL HIM

Cut over her shoulder.

Her head, arms, and pistol remain softly blurred in the left foreground. The man stands near the kitchen counter in the background.

His head tilts slightly. His cloudy eyes stare at her, and his arms hang at his sides.

Keep their distance and opposing positions readable.

00:03–00:04 — SHE HOLDS HER AIM

Cut to a frontal medium shot of the woman.

Both arms remain extended. She keeps looking at him, breathing visibly through the tension.

The doorway and window establish the same room behind her.

00:04–00:05.2 — HIS FACE

Cut to a close-up of the man.

His upper lip lifts, his teeth become visible, and his expression grows more threatening.

His face remains recognizably human beneath the signs of infection.

00:05.2–00:06.5 — HER DECISION

Cut tighter on the woman's face.

A tear travels down her cheek. Her lower lip trembles slightly.

She continues looking directly at him. Her expression gradually shifts from fearful determination to grief and tenderness.

00:06.5–00:09.5 — SHE OPENS HER ARMS

Return to the frontal medium shot.

She slowly lowers the pistol from its aiming position.

Her LEFT hand releases its supporting grip. She separates her arms and opens them wide, inviting him into an embrace.

The pistol stays in her RIGHT hand, lowered and directed away from him as that arm moves outward.

Hold briefly on her open arms and tearful face. Her posture is vulnerable and deliberate.

00:09.5–00:10.1 — HE RUSHES FORWARD

Cut to the man's close-up.

He opens his mouth and suddenly lunges toward her. His face rapidly approaches the lens with natural motion blur.

00:10.1–00:10.7 — SHE CLOSES HER EYES

Cut to the woman's face.

She closes her eyes and stays in place, her arms still open outside the close framing.

Her expression remains sorrowful and calm.

00:10.7–00:11 — CONTACT

Cut to a medium side view of the kitchen.

The woman stands on SCREEN LEFT. The man rushes in from SCREEN RIGHT.

His arms reach around her shoulders as their bodies meet. She begins closing her arms around him, keeping the pistol-bearing hand outside their bodies.

Cut at the moment they come together. The consequences of the attack remain outside the image.

00:11–00:12.6 — MATCH CUT INTO THEIR PAST

Cut directly to the SAME couple in the sunlit field, already meeting in a loving embrace.

Maintain the woman on SCREEN LEFT and the man on SCREEN RIGHT at the cut. Match the placement of their shoulders and the direction of their movement so the embrace visually continues across the change of location.

They are healthy and wearing their memory outfits. These scenes take place before his infection.

His arms wrap around her shoulders; hers close around his torso. They lose their balance playfully and sink together into the tall grass.

She settles onto her back while he supports himself beside and above her.

00:12.6–00:14.5 — HIS SMILE

Cut to a close-up of the healthy man leaning over her.

He laughs softly with an open, affectionate expression.

Her hand enters the frame and rests against his cheek. He turns his face slightly into her palm.

Warm sunlight outlines his hair. His attention stays on her.

00:14.5–00:16.3 — HER ANSWERING LOOK

Reverse to a close-up of the woman lying in the grass.

Part of his shoulder and face occupies the soft foreground.

She smiles up at him, eyes narrowing naturally with happiness. A loose strand of hair crosses her cheek.

Let this expression echo the earlier close-up of her tearful face in the kitchen.

00:16.3–00:18.3 — A SMALL SHARED JOKE

Cut forward to the couple sitting beside each other in the grass.

She notices a dry grass stem caught in his hair, reaches up, and carefully removes it.

She holds it between them with an amused smile. He looks at the stem, then back at her, and they both laugh.

Keep the gesture simple and clearly visible.

00:18.3–00:20 — THEIR HANDS FIND EACH OTHER

Cut to a close view of their hands as they stand side by side.

Her hand brushes his. He turns his palm toward hers, and their fingers interlace.

Their joined hands remain connected as they begin moving forward. The camera briefly follows the hands against the softly glowing grass.

00:20–00:22.5 — RUNNING THROUGH THE FIELD

Cut to a wider rear view.

The woman runs on the LEFT and the man on the RIGHT, holding the same joined hands.

They run away through the tall grass toward the warm light. She looks across at him briefly, and he returns the glance.

The camera follows with gentle human movement. Nearby grass passes through the foreground, and their clothing moves naturally with their strides.

00:22.5–00:24.3 — TOGETHER AT SUNSET

Cut forward to them seated on the hillside, backs toward the camera.

She sits on the LEFT and he sits on the RIGHT. Her arm rests around his shoulders.

He leans comfortably toward her as they watch the low sun over the distant hills.

Their movement settles. The pace becomes quieter.

00:24.3–00:27 — A LAST TENDER GESTURE

Cut closer from behind and slightly to the side.

He rests his head against her shoulder. She gently kisses the top of his head, holds the contact for a brief moment, then looks back toward the sunset.

He remains tucked against her. Their closeness feels familiar and unperformed.

00:27–00:29.6 — FINAL WIDE VIEW

Cut to a very wide view of the hillside.

The embracing couple appears small near the lower centre of the frame, surrounded by tall grass beneath a broad pink-and-gold evening sky.

Hold this peaceful composition. The story ends within the memory.

00:29.6–00:30 — END

Cut directly to black for the remaining fraction of a second.

CONTINUITY

The emotional progression is: she aims → sees his aggression → struggles to shoot → lowers the weapon → opens her arms → he rushes forward → she closes her eyes → their bodies meet → the contact continues through a cut into a loving embrace from the past.

The kitchen sequence remains one continuous present-day event. The pistol stays in her RIGHT hand throughout that sequence and remains unfired.

The memories use the same two people in their established healthy appearances and light clothing. Their intimacy is shown through reciprocal looks, touch, shared laughter, joined hands, and the final embrace.

The transition into the past occurs through a cut on matching physical action. Every memory retains the same field, consistent clothing, and warm light progressing toward sunset.

Keep the image free of captions, subtitles, titles, logos, watermarks, and interface elements.

AUDIO

Natural scene sound only. Music will be added separately.
