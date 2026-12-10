# Changelog

## 0.1.1 (10 Dec 2026), source update

**Pose transfer: skeletons fixed (Advanced Edit → Pose transfer)**
- Cause: each detected person was cropped tightly and then stretched to the pose model's input shape. On some photos this lost the hips and legs.
- Fix: each crop is now padded and keeps its shape. Keypoints are mapped back to the full photo. Points below the confidence threshold, or outside the person's box (+10%), are never drawn. This also removes the stray hand that sometimes appeared in a corner.
- Overlapping boxes that are really the same person are merged, so two people give exactly two skeletons.
- Measured on synthetic test pictures:
  - one standing person, one walking person, two people side by side: 17/17 body points, 2/2 hips, 4/4 limbs each
  - previously 0/2 hips on the side-by-side picture
  - pose extraction p95: 11.9 s
- Safer approval: "Use this skeleton" stays disabled when any person is missing a hip or has fewer than 2 complete limbs. The app explains why in plain words, and says when the photo looks cropped.
- Known limit: for people hugging or in close contact, an arm may still be partly missing (3/4 and 2/4 limbs in the test). The approval check then asks you to choose another photo.
- New tests: `pose_selftest.py` (9 tests). All existing self-tests still pass.

## 0.1.0 (8 Dec 2026)
- First public release. See the GitHub release page.
