Scriptname CoopMantellaRange extends Quest
; Mantella conversations work only near the NPC. See MANTELLA.md "How close you must be".
; Built into "Co-op Mantella Range" by tools/mantella_range.py (its small compiler knows only the Papyrus used here).
;
; Mantella itself never looks at the distance once a conversation runs. This quest does, once a second:
; - everyone you talk to is out of range for four seconds: the conversation ends the way Mantella's own End spell ends
;   it, so the NPC still remembers what was said
; - only some of a group are: those leave the conversation, the others go on
; You can start a conversation within the "Trigger Distance" of Mantella's own menu (MantellaEffectScript.psc and
; Mantella check that) and it lasts until half as far again, so a step back doesn't cut it off.
; The quest has no stages, so Skyrim Together never syncs it.

MantellaConversation Property Conversation Auto

Int farAway ; seconds in a row that somebody was out of range; below 0 = we have ended it, Mantella is still saving

Event OnInit()
	RegisterForSingleUpdate(5.0)
EndEvent

Event OnUpdate()
	MantellaRepository settings = Conversation.repository
	; 20 m is Mantella's default: across a whole inn. Any other value is the player's own choice.
	If settings.radiantDistance == 20.0
		settings.radiantDistance = 8.0
	EndIf
	If Conversation.IsRunning()
		CheckDistance(settings.radiantDistance * 1.5 * 71.021) ; meters to game units
		RegisterForSingleUpdate(1.0)
	Else
		farAway = 0
		RegisterForSingleUpdate(3.0)
	EndIf
EndEvent

Function CheckDistance(Float limit)
	Actor player = Conversation.PlayerRef
	Actor gone
	Int near = 0
	Int i = Conversation.CountActorsInConversation()
	While i > 0
		i -= 1
		Actor npc = Conversation.GetActorInConversationByIndex(i)
		If npc && npc != player
			; not loaded: in another place, or so far off that the game has dropped them
			If npc.Is3DLoaded() && npc.GetDistance(player) <= limit
				near += 1
			Else
				gone = npc
			EndIf
		EndIf
	EndWhile
	If !gone
		farAway = 0
		Return
	EndIf
	farAway += 1
	If farAway < 4
		Return
	EndIf
	If near == 0
		Debug.Notification("You walked away from the conversation.")
		Conversation.EndConversation()
		farAway = -300 ; ask again only if it still runs five minutes later
	Else
		Actor[] leaving = new Actor[1]
		leaving[0] = gone
		Conversation.RemoveActorsFromConversation(leaving)
		farAway = 3 ; the next one a second later
	EndIf
EndFunction
