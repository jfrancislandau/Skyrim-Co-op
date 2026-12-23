; Mantella 0.14's own script, replaced by tools/mantella_range.py: the Co-op Mantella Range quest does what stood here,
; after checking that you are near the NPC.
Scriptname MantellaEffectScript extends activemagiceffect

MantellaConversation property conversation auto

event OnEffectStart(Actor target, Actor caster)
    CoopMantellaRange range = Game.GetFormFromFile(2048, "Co-op Mantella Range.esp") as CoopMantellaRange ; form 0x800
    if !range
        Debug.Notification("Mantella needs the plugin Co-op Mantella Range.esp. Turn it on in Mod Organizer.")
        return
    endIf
    range.SpellHit(target, caster)
endEvent
