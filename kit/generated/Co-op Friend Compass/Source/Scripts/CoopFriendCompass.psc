Scriptname CoopFriendCompass extends Quest
; Shows the other co-op players on the compass and the map, with their names. See COOP_GUIDE.md "Seeing each other".
; Built into "Co-op Friend Compass" by tools/friend_compass.py (its small compiler knows only the Papyrus used here).
;
; Skyrim Together puts each other player who is near you into your game as a temporary actor, and tells scripts which
; actors those are. This quest has one marker and one objective per friend: it keeps the marker where the friend is.
; Only the marker is a quest target, never the friend's actor: that one must not end up in a save.
; When the friend gets out of range (about two map cells) or goes through a door, their actor is gone. The marker then
; stays where they were last seen, so it leads to that door, and goes away after ten minutes.
; The quest has no stages, so Skyrim Together never syncs it: each player's compass is their own.

ObjectReference[] Property Markers Auto
; 1 = follow any temporary actor (player.placeatme), to test without a second player
GlobalVariable Property TestMode Auto

String[] friendNames ; "" = free
Int[] friendIds      ; the friend's actor, 0 = out of range
Float[] lastSeen     ; real time, starts at 0 with every game launch
Int[] others         ; temporary actors that are no players, asked again once a minute
Int othersCount
Int tick
Bool tracked

Event OnInit()
	friendNames = new String[8]
	friendIds = new Int[8]
	lastSeen = new Float[8]
	others = new Int[32]
	RegisterForSingleUpdate(5.0)
EndEvent

Event OnUpdate()
	If tick >= 120
		tick = 0
		othersCount = 0
		others = new Int[32]
	EndIf
	If tick % 6 == 0
		FindFriends()
	EndIf
	tick += 1
	Int slot = 0
	While slot < Markers.Length
		If friendNames[slot] != ""
			UpdateFriend(slot)
		EndIf
		slot += 1
	EndWhile
	RegisterForSingleUpdate(0.5)
EndEvent

Function FindFriends()
	Actor[] nearby = PO3_SKSEFunctions.GetActorsByProcessingLevel(0)
	Int i = 0
	While i < nearby.Length
		Actor candidate = nearby[i]
		If candidate
			Int id = candidate.GetFormID()
			; temporary references are FF000000 and up: -16777216 to -1 as an Int
			If id >= -16777216 && id < 0 && friendIds.Find(id) < 0 && others.Find(id) < 0
				If TestMode.GetValue() > 0.0 || SkyrimTogetherUtils.IsRemotePlayer(candidate)
					AddFriend(candidate, id)
				ElseIf othersCount < others.Length
					others[othersCount] = id
					othersCount += 1
				EndIf
			EndIf
		EndIf
		i += 1
	EndWhile
EndFunction

Function AddFriend(Actor friend, Int id)
	String friendName = friend.GetDisplayName()
	If friendName == "" || friend.IsDeleted()
		Return
	EndIf
	Int slot = friendNames.Find(friendName)
	If slot < 0
		slot = friendNames.Find("")
	EndIf
	If slot < 0
		Return
	EndIf
	friendNames[slot] = friendName
	friendIds[slot] = id
	UpdateFriend(slot)
	If !IsObjectiveDisplayed(slot + 1)
		SetObjectiveDisplayed(slot + 1, True)
	EndIf
	If !tracked ; once: after that, tracking it or not in the journal is the player's choice
		tracked = True
		SetActive(True)
	EndIf
EndFunction

Function UpdateFriend(Int slot)
	Float now = Utility.GetCurrentRealTime()
	Actor friend
	If friendIds[slot] != 0
		friend = Game.GetFormEx(friendIds[slot]) as Actor
		; the game reuses temporary ids, so check the name too
		If friend
			If friend.IsDeleted() || friend.GetDisplayName() != friendNames[slot]
				friend = None
			EndIf
		EndIf
	EndIf
	If friend
		Markers[slot].MoveTo(friend)
		lastSeen[slot] = now
		PO3_SKSEFunctions.SetObjectiveText(self, friendNames[slot], slot + 1)
		Return
	EndIf
	friendIds[slot] = 0
	Float away = now - lastSeen[slot]
	If away < 0.0 || away > 600.0 ; below 0: a save from an earlier session
		SetObjectiveDisplayed(slot + 1, False)
		friendNames[slot] = ""
	Else
		PO3_SKSEFunctions.SetObjectiveText(self, friendNames[slot] + " (last seen)", slot + 1)
	EndIf
EndFunction
