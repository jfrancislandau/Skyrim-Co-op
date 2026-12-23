Scriptname CoopMantellaRange extends Quest
; Mantella conversations work only near the NPC. See MANTELLA.md "How close you must be".
; Built into "Co-op Mantella Range" by tools/mantella_range.py (its small compiler knows only the Papyrus used here).
;
; Starting one: the Mantella spell comes here first (MantellaEffectScript.psc), see SpellHit.
; Ending one: Mantella itself never looks at the distance once a conversation runs. This quest does, once a second:
; - everyone you talk to is out of range for four seconds: the conversation ends the way Mantella's own End spell ends
;   it, so the NPC still remembers what was said
; - only some of a group are: those leave the conversation, the others go on
; You can start a conversation within the "Trigger Distance" of Mantella's own menu, and it lasts until half as far
; again, so a step back doesn't cut it off.
; The quest has no stages, so Skyrim Together never syncs it.

MantellaConversation Property Conversation Auto

Int farAway ; seconds in a row that somebody was out of range; below 0 = we have ended it, Mantella is still saving
Int block ; tenths of a second for which no group conversation may start, see BlockGroup
Bool blocked ; Mantella's quest runs only because of BlockGroup
Actor wanted ; whom to talk to once Mantella has answered or saved
String saving ; Mantella's answer to "are you still saving the last conversation?": yes or no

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

; The Mantella spell or power has hit somebody.
Function SpellHit(Actor target, Actor caster)
	If caster != Conversation.PlayerRef
		Return ; the other player's spell: Skyrim Together repeats it here, but the conversation is theirs
	EndIf
	If caster.GetDistance(target) > Conversation.repository.radiantDistance * 71.021
		Debug.Notification(target.GetDisplayName() + " is too far away to talk to.")
		BlockGroup()
		Return
	EndIf
	If blocked
		blocked = False
		block = 0
		Begin(target)
	ElseIf !Conversation.IsRunning()
		Conversation.Start()
		Begin(target)
	ElseIf wanted
		wanted = target ; a second cast while the first one waits: the last one counts
	Else
		wanted = target
		AskMantella()
		wanted = None
	EndIf
EndFunction

Function Begin(Actor target)
	Actor[] actors = new Actor[2]
	actors[0] = Conversation.PlayerRef
	actors[1] = target
	Debug.Notification("Starting conversation...")
	Conversation.StartConversation(actors)
EndFunction

; A second after every cast Mantella starts a conversation with whoever is near, unless one runs by then: that is meant
; for a cast that hits nobody. After a cast that was refused, Mantella's quest runs for a moment, without a conversation.
Function BlockGroup()
	Bool already = block > 0
	block = 25
	If already
		Return
	EndIf
	While block > 0
		If !Conversation.IsRunning()
			blocked = True
			Conversation.Start()
		EndIf
		Utility.Wait(0.1)
		block -= 1
	EndWhile
	If blocked
		blocked = False
		If Conversation.CountActorsInConversation() > 0
			Conversation.CleanupConversation() ; somebody was added by another way than the spell, to nothing
		Else
			Conversation.Stop()
		EndIf
	EndIf
EndFunction

; A conversation runs. Join it, but not if it is over and Mantella is still writing the NPC's memories: then wait.
; proximity.py in Mantella.exe answers; the quest itself looks the same in both cases.
Function AskMantella()
	saving = ""
	RegisterForModEvent("SKSE_HTTP_OnHttpReplyReceived", "OnHttpReplyReceived")
	Int question = SKSE_HTTP.createDictionary()
	SKSE_HTTP.setString(question, "mantella_request_type", "mantella_initialize")
	SKSE_HTTP.setString(question, "coop_question", "saving?")
	SKSE_HTTP.sendLocalhostHttpRequest(question, Conversation.repository.HttpPort, "mantella")
	Int tenths = 0
	While saving == "" && tenths < 20
		Utility.Wait(0.1)
		tenths += 1
	EndWhile
	UnregisterForModEvent("SKSE_HTTP_OnHttpReplyReceived")
	If saving != "yes"
		If Conversation.IsPlayerInConversation()
			Debug.Notification("Adding " + wanted.GetDisplayName() + " to conversation...")
		Else
			Debug.Notification("Adding player to conversation...") ; two NPCs were talking to each other
		EndIf
		Actor[] actors = new Actor[2]
		actors[0] = Conversation.PlayerRef
		actors[1] = wanted
		Conversation.AddActorsToConversation(actors)
		Return
	EndIf
	Debug.Notification("One moment: the last conversation is still being saved.")
	tenths = 0
	While !Conversation.IsStopped() && tenths < 300 ; not IsRunning: a quest that is still stopping can't start
		Utility.Wait(0.1)
		tenths += 1
	EndWhile
	If !Conversation.IsStopped()
		Debug.Notification("Still saving the last conversation. Try again in a moment.")
	ElseIf wanted.GetDistance(Conversation.PlayerRef) > Conversation.repository.radiantDistance * 71.021
		Debug.Notification(wanted.GetDisplayName() + " is too far away to talk to.")
	Else
		Conversation.Start()
		Begin(wanted)
	EndIf
EndFunction

Event OnHttpReplyReceived(Int reply)
	String answer = SKSE_HTTP.getString(reply, "coop_saving", "")
	If answer != ""
		saving = answer
	EndIf
EndEvent
