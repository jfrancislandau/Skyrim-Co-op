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
; It also starts Mantella.exe again when that has crashed, see LookAfterMantella.
; The quest has no stages, so Skyrim Together never syncs it.

MantellaConversation Property Conversation Auto

Int farAway ; seconds in a row that somebody was out of range; below 0 = we have ended it, Mantella is still saving
Int block ; tenths of a second for which no group conversation may start, see BlockGroup
Bool blocked ; Mantella's quest runs only because of BlockGroup
Actor[] waiting ; the people the spell has hit who aren't in a conversation yet, from 1 on; all other places hold the player
Int count ; how many they are
Int busy ; above 0: a cast is being handled, and takes along whoever is hit meanwhile
String saving ; Mantella's answer to "are you still saving the last conversation?": yes or no; error: it can't be reached
Float seen ; the game's clock at the last update. It begins at 0 whenever the game is started
Bool look ; see whether Mantella.exe runs: the game has just started, or a conversation is over
Bool answered ; it has answered since the game was started
Int starts ; how often it was started again since then

Event OnInit()
	RegisterForSingleUpdate(5.0)
EndEvent

Event OnUpdate()
	If busy > 0
		busy -= 1
		If busy == 0
			count = 0 ; minutes have passed: the game has lost the script that handled the cast. The spell must work again
		EndIf
	EndIf
	Float now = Utility.GetCurrentRealTime()
	If now < seen
		answered = False
		starts = 0
	EndIf
	If now < seen || now > seen + 15.0 ; 15 seconds without an update: a save was loaded, perhaps in a new game
		look = True
	EndIf
	seen = now
	MantellaRepository settings = Conversation.repository
	; 20 m is Mantella's default: across a whole inn. Any other value is the player's own choice.
	If settings.radiantDistance == 20.0
		settings.radiantDistance = 8.0
	EndIf
	If Conversation.IsRunning()
		CheckDistance(settings.radiantDistance * 1.5 * 71.021) ; meters to game units
		look = True
		RegisterForSingleUpdate(1.0)
	Else
		farAway = 0
		If look && busy == 0
			look = False
			LookAfterMantella()
			seen = Utility.GetCurrentRealTime()
		EndIf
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
	; Until busy is set nothing here calls another script, so no other cast can come in between.
	Remember(target, caster)
	If busy > 0
		Return
	EndIf
	Bool fresh = False ; if Mantella's quest runs, then because of us, and nobody talks yet
	Int tenths = 0
	While count > 0
		busy = 60
		If blocked
			blocked = False
			block = 0
			Begin()
		ElseIf !fresh && Conversation.IsRunning()
			AskMantella()
		ElseIf tenths < 300
			fresh = True
			Conversation.Start()
			If Conversation.IsRunning()
				Begin()
				fresh = False
			Else ; it is still stopping, and can't start yet
				Utility.Wait(0.1)
				tenths += 1
			EndIf
		Else
			count = 0
			Debug.Notification("Still saving the last conversation. Try again in a moment.")
		EndIf
		If !Conversation.IsRunning() && Conversation.CountActorsInConversation() > 0
			Conversation.CleanupConversation() ; it ended while somebody was being added: the next one starts without them
		EndIf
	EndWhile
	busy = 0
EndFunction

Function Remember(Actor target, Actor player)
	If count == 0
		waiting = new Actor[6]
		Int i = 0
		While i < 6
			waiting[i] = player ; Mantella skips who is there already, but not an empty place
			i += 1
		EndWhile
	EndIf
	If count < 5
		count += 1
	EndIf
	waiting[count] = target
EndFunction

Function Begin()
	Actor[] people = waiting
	count = 0 ; the next cast makes a new list
	look = True ; if it fails, it may be over before the next update
	Debug.Notification("Starting conversation...")
	Conversation.StartConversation(people)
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
	AskWhetherSaving(30) ; Windows takes over two seconds to say that Mantella isn't running
	StopListening()
	If saving == "error"
		count = 0 ; Mantella's own script shows the error and ends the conversation
	ElseIf saving != "yes" && Conversation.IsRunning()
		Join()
	Else
		WaitUntilSaved()
	EndIf
EndFunction

Function AskWhetherSaving(Int limit)
	saving = ""
	RegisterForModEvent("SKSE_HTTP_OnHttpReplyReceived", "OnHttpReplyReceived")
	RegisterForModEvent("SKSE_HTTP_OnHttpErrorReceived", "OnHttpErrorReceived")
	Int question = SKSE_HTTP.createDictionary()
	SKSE_HTTP.setString(question, "mantella_request_type", "mantella_initialize")
	SKSE_HTTP.setString(question, "coop_question", "saving?")
	SKSE_HTTP.sendLocalhostHttpRequest(question, Conversation.repository.HttpPort, "mantella")
	Int tenths = 0
	While saving == "" && tenths < limit
		Utility.Wait(0.1)
		tenths += 1
	EndWhile
EndFunction

Function StopListening()
	UnregisterForModEvent("SKSE_HTTP_OnHttpReplyReceived")
	UnregisterForModEvent("SKSE_HTTP_OnHttpErrorReceived")
EndFunction

; Mantella.exe starts with the game. Now and then it crashes in its first two seconds, inside a file that the sound card's
; software (Nahimic) puts into every program, and all NPCs would stay silent until the game is started again. So: is it
; there? Asked once after the game was started and after every conversation. If it can't be reached for a minute, start it
; again. That takes a while, so then it gets two minutes, and a slow PC is never cut off for ever. If it has answered
; before in this game, it has crashed since then, and a few seconds are enough.
Function LookAfterMantella()
	If !MiscUtil.FileExists("Data/SKSE/Plugins/MantellaSoftware/Mantella.exe")
		Return ; the AI voices aren't set up on this PC: mantella_mirror.py has put it out of the way
	EndIf
	Int tries = 9
	If answered
		tries = 2
	ElseIf starts > 0
		tries = 18
	EndIf
	While tries > 0
		tries -= 1
		; Mantella's own script would show every "can't be reached" on the screen
		Conversation.UnregisterForModEvent("SKSE_HTTP_OnHttpErrorReceived")
		AskWhetherSaving(100)
		Conversation.RegisterForModEvent("SKSE_HTTP_OnHttpErrorReceived", "OnHttpErrorReceived")
		If saving != "error"
			If saving != ""
				answered = True
				starts = 0
			EndIf
			If busy == 0
				StopListening() ; else a cast is asking too, and stops it
			EndIf
			Return ; it is there, though perhaps too busy to answer
		EndIf
		If Conversation.IsRunning() ; begun meanwhile, and its own error may have been the one that nobody showed
			AskWhetherSaving(100) ; Mantella's script hears this one: it says so and ends the conversation
		EndIf
		If busy == 0
			StopListening()
		EndIf
		Utility.Wait(4.5)
		If Conversation.IsRunning()
			Return ; the next look is after this one
		EndIf
	EndWhile
	If starts >= 3
		Debug.Notification("The AI voices don't start. Close the game and press Play again.")
		Return
	EndIf
	starts += 1
	answered = False
	look = True ; did it help?
	Debug.Notification("The AI voices weren't running. Starting them again, give them half a minute.")
	MantellaLauncher.LaunchMantellaExe()
EndFunction

Function Join()
	Bool playerTalks = Conversation.IsPlayerInConversation()
	Actor[] people = waiting
	Int left = count
	count = 0 ; the next cast makes a new list
	If !playerTalks
		Debug.Notification("Adding player to conversation...") ; two NPCs were talking to each other
		left = 0
	EndIf
	Int i = 1
	While i <= left
		Actor npc = people[i]
		Debug.Notification("Adding " + npc.GetDisplayName() + " to conversation...")
		i += 1
	EndWhile
	Conversation.AddActorsToConversation(people)
EndFunction

Function WaitUntilSaved()
	If saving == "yes"
		Debug.Notification("One moment: the last conversation is still being saved.")
	EndIf
	Int tenths = 0
	While Conversation.IsRunning() && tenths < 300
		Utility.Wait(0.1)
		tenths += 1
	EndWhile
	Actor player = Conversation.PlayerRef
	Actor last = waiting[count]
	count = 0
	If tenths >= 300
		Debug.Notification("Still saving the last conversation. Try again in a moment.")
	ElseIf last.GetDistance(player) > Conversation.repository.radiantDistance * 71.021
		Debug.Notification(last.GetDisplayName() + " is too far away to talk to.")
	Else
		Remember(last, player) ; you may have changed your mind meanwhile: the last cast counts
	EndIf
EndFunction

Event OnHttpReplyReceived(Int reply)
	String answer = SKSE_HTTP.getString(reply, "coop_saving", "")
	If answer != ""
		saving = answer
	EndIf
EndEvent

Event OnHttpErrorReceived(Int reply)
	saving = "error"
EndEvent
