; Mantella 0.14's own script with one check added by tools/mantella_range.py: you must be near the NPC to start.
Scriptname MantellaEffectScript extends activemagiceffect

MantellaConversation property conversation auto

event OnEffectStart(Actor target, Actor caster)
    ; co-op: the spell itself has no range limit. Trigger Distance is in meters, 71.021 game units each.
    if caster.GetDistance(target) > conversation.repository.radiantDistance * 71.021
        Debug.Notification(target.GetDisplayName() + " is too far away to talk to.")
        return
    endIf
    Actor[] actors = new Actor[2]
    actors[0] = caster
    actors[1] = target
    if(!conversation.IsRunning())
        Debug.Notification("Starting conversation...")
        conversation.Start()
        conversation.StartConversation(actors)
    Else
        if conversation.IsPlayerInConversation()
            Debug.Notification("Adding "+actors[1].GetDisplayName()+" to conversation...")
        Else
            ; If player is joining what was previously a radiant conversation
            Debug.Notification("Adding player to conversation...")
        endIf
        conversation.AddActorsToConversation(actors)
    endIf
endEvent
