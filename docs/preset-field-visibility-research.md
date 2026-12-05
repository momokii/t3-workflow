# Preset visibility in the New ticket dialog

Research note, 2026-12-03. Scope: the board's **New ticket** dialog and the shared edit-dialog path;
the adopt dialog has no harness/model pickers.

## Question

When the preset select is on **— manual —**, the Harness and Model pickers should be visible so a
person can choose them. When a named preset is selected, the preset supplies both values, so those two
pickers should not be shown. Is that what the current board does?

Before the change: **no.** The dialog always rendered Harness and Model
(`board/static/index.html:676-679` before this change), and the preset change handler only copied the
preset's provider/model into the controls (`:2569-2576`); it never hid them. The screenshot supplied
with the report shows exactly that: preset on **— manual —**, Harness and Model visible.

## Sources

- The board markup is the primary source for the current shape:
  `board/static/index.html:674-679` (preset, harness, model, hints).
- The current change handler is the primary source for the missing transition:
  `board/static/index.html:2569-2576` (set provider, fill models, no visibility change).
- The board's own usage contract says a preset fills the harness and model, and manual keeps the
  selection (`docs/usage.md:166-169`).
- The ticket-submit payload always sends `profile`, `provider` and `model`
  (`board/static/index.html:2599-2605`), so hiding the pickers does not remove the values from the
  request; the preset must still write them.
- There is no external API or T3 setting that owns this visibility: it is a local dialog rule.

## Behaviour contract

1. **Manual** (`profile` value empty): show the Harness/Model group; both are required and editable.
2. **Named preset**: set `provider` and `model` from the preset, hide the group, and remove `required`
   from the hidden controls so browser validation cannot block an otherwise valid preset submission.
3. **Switch back to manual**: show the group again, keeping the current values so the person can
   adjust them.
4. **Edit a ticket with an explicit provider/model that differs from its recorded preset**: show the
   group, because the ticket's explicit pair overrides the preset; do not silently overwrite it.
5. **Project default preset**: applying it follows the named-preset rule; it does not leave a hidden
   manual field with an invalid empty value.
6. **Unavailable preset**: if the preset names a disabled harness or a missing model, show the manual
   group, clear the fallback pair, and require a manual choice; never submit a fallback pair that would
   override the preset server-side.

## Implementation

- New wrapper `#manual-model-fields` around Harness/Model and their hints.
- `syncPresetFields(form, applyPreset)`:
  - looks up the preset in `state.catalog.presets`;
  - applies provider/model only when the profile change asks for it;
  - hides the group and clears `required` when the preset matches the current pair;
  - shows the group and restores `required` for manual or an explicit override.
- `#preset-hint` states which mode is active and how to override a preset.
- `profile` changes use `syncPresetFields(form, true)`; dialog open and edit call it without
  re-applying values.

## Verification

- Static board test asserts the wrapper, `aria-controls`, dynamic hint and toggle function are present.
- Browser smoke: open **New ticket** with a catalogue that has a preset, assert manual shows the
  group, selecting the preset hides it and sets both values, and selecting manual shows it again.
- `make check` and the browser smoke are the gate; no source API changed.
