; Mantella 0.14's own script with one check more, see tools/mantella_range.py.
Scriptname MantellaEndConversationScript extends activemagiceffect

event OnEffectStart(Actor target, Actor caster)
    MantellaConversation conversation = Quest.GetQuest("MantellaConversation") as MantellaConversation
    if(caster != conversation.PlayerRef)
        return ; the other player's spell: Skyrim Together repeats it here, but it is meant for their conversation
    endIf
    if(conversation.IsRunning())
        conversation.EndConversation()
    endIf
endEvent
