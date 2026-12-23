; Mantella 0.14's own script with one check more, see tools/mantella_range.py.
Scriptname MantellaRemoveNpcEffect extends activemagiceffect

MantellaConversation property conversation auto

event OnEffectStart(Actor target, Actor caster)
    if(caster != conversation.PlayerRef)
        return ; the other player's spell: Skyrim Together repeats it here, but it is meant for their conversation
    endIf
    Actor[] actors = new Actor[1]
    actors[0] = target
    if(conversation.IsRunning())
        conversation.RemoveActorsFromConversation(actors)
    endIf
endEvent
