// Z-ICP Legacy - ICP Align for ZBrush 2021 to 2025 (ZScript).                          v1.4.0
// Adds ZPlugin > Z-ICP Legacy. Same alignment as Z-ICP for ZBrush 2026+, through a small
// Python helper (server\legacy_bridge.py) that this plugin starts by itself.
//
// This is a template, not the plugin (so it is not a .txt file: ZScript > Load won't list it).
// install.bat writes legacy\build\ZIcpLegacy.txt with your Z-ICP folder filled in. Load that
// one with ZScript > Load.
//
// The plugin and the helper talk through files in <Z-ICP>\work\legacy:
//   request.txt/.bin from here, progress.bin/.txt and reply.txt/.bin back (see legacy_bridge.py)

[VarDef, zLegacy, "@@LEGACY_DIR@@"]
[VarDef, zHelper, "@@HELPER_BAT@@"]
[VarDef, zTitle, "Z-ICP Legacy"]
[VarDef, zReady, 0]
[VarDef, zBS, ""]
[VarDef, zQ, ""]
[VarDef, zReqBin, ""]
[VarDef, zReqTxt, ""]
[VarDef, zRepBin, ""]
[VarDef, zRepTxt, ""]
[VarDef, zProgBin, ""]
[VarDef, zProgTxt, ""]
[VarDef, zTxt, ""]
[VarDef, zMsg, ""]
[VarDef, zQuiet, ""]
[VarDef, zPath1, ""]
[VarDef, zPath2, ""]
[VarDef, zNote, ""]
[VarDef, zCmd, ""]
[VarDef, zSeq, 0]
[VarDef, zStatus, 0]
[VarDef, zId1, 0]
[VarDef, zId2, 0]
[VarDef, zExpPts, 0]
[VarDef, zHasBox, 0]
[VarDef, zEb(6), 0]
[VarDef, zSrcN, 0]
[VarDef, zTgtN, 0]
[VarDef, zDone, 0]
[VarDef, zClaimed, 0]
[VarDef, zLaunched, 0]
[VarDef, zNoLaunch, 0]
[VarDef, zFail, 0]
[VarDef, zFrac, 0]
[VarDef, zTmp, 0]
[VarDef, zTmp2, 0]
[VarDef, zOff, 0]
[VarDef, zI, 0]
[VarDef, zJ, 0]
[VarDef, zK, 0]
[VarDef, zTrial, 0]
[VarDef, zTrialR, 0]
[VarDef, zAlt, ""]
[VarDef, zVerify, ""]
[VarDef, zMsgA, ""]
[VarDef, zReuse, 0]
[VarDef, zReuseR, 0]
[VarDef, zSame, 0]
[VarDef, zCurT(12), 0]
[VarDef, zLT(12), 0]
[VarDef, zLTPath, ""]
[VarDef, zCnt, 0]
[VarDef, zB(6), 0]
[VarDef, zSize, 0]
[VarDef, zDiff, 0]
[VarDef, zBack, 0]
[VarDef, zSIdx, 0]
[VarDef, zTIdx, 0]
[VarDef, zIdx, 0]
[VarDef, zOk, 0]
[VarDef, zWarn, ""]
[VarDef, tx1, 0]
[VarDef, ty1, 0]
[VarDef, tz1, 0]
[VarDef, tx2, 0]
[VarDef, ty2, 0]
[VarDef, tz2, 0]
[VarDef, tLen, 0]

// ---------------------------------------------------------------------------------------
// setup and request files
// ---------------------------------------------------------------------------------------
[RoutineDef, zInit,
	[If, zReady == 0,
		[VarSet, zBS, [StrFromAsc, 92]]
		[VarSet, zQ, [StrFromAsc, 34]]
		[VarSet, zReqBin, [StrMerge, #zLegacy, #zBS, "request.bin"]]
		[VarSet, zReqTxt, [StrMerge, #zLegacy, #zBS, "request.txt"]]
		[VarSet, zRepBin, [StrMerge, #zLegacy, #zBS, "reply.bin"]]
		[VarSet, zRepTxt, [StrMerge, #zLegacy, #zBS, "reply.txt"]]
		[VarSet, zProgBin, [StrMerge, #zLegacy, #zBS, "progress.bin"]]
		[VarSet, zProgTxt, [StrMerge, #zLegacy, #zBS, "progress.txt"]]
		// the template itself loaded, or the Z-ICP folder moved since install.bat: stop here
		// instead of writing requests to a folder that does not exist ("Unable to Save File")
		[VarSet, zTxt, [StrMerge, [StrFromAsc, 64], [StrFromAsc, 64]]]
		[If, [StrFind, #zTxt, #zLegacy] > -1,
			[MessageOK, "This is the Z-ICP Legacy template, not the plugin. Run install.bat in your Z-ICP folder, then in ZBrush use ZScript > Load on legacy\build\ZIcpLegacy.txt (the file install.bat names at the end).", #zTitle]
			[Exit]
		]
		[If, [FileExists, #zHelper] == 0,
			[VarSet, zMsg, [StrMerge, "Z-ICP not found: ", #zHelper, " - moved? Run install.bat again, then ZScript > Load its legacy\build\ZIcpLegacy.txt."]]
			[MessageOK, #zMsg, #zTitle]
			[Exit]
		]
		// sequence numbers start from ZBrush's run time so an old reply never matches
		[VarSet, zTmp, [ZBrushInfo, 2]]
		[VarSet, zSeq, INT(zTmp * 10) + 1]
		[VarSet, zReady, 1]
	]
]

// starts a new request: 48 zeroed slots, the header and the active SubTool's id
[RoutineDef, zBegin,
	[RoutineCall, zInit]
	[VarSet, zSeq, zSeq + 1]
	[MemDelete, ZIcpReq]
	[MemCreate, ZIcpReq, 192, 0]
	[MemWrite, ZIcpReq, 7001, 0, 0]
	[MemWrite, ZIcpReq, 1, 0, 4]
	[MemWrite, ZIcpReq, zSeq, 0, 8]
	[MemWrite, ZIcpReq, action, 0, 12]
	[MemWrite, ZIcpReq, [SubToolGetID], 5, 16]
	[MemWrite, ZIcpReq, [ZBrushInfo, 0], 0, 164]
	[VarSet, zTxt, "-"]
	, action]

// float into slot n
[RoutineDef, zPut,
	[MemWrite, ZIcpReq, val, 0, slot * 4]
	, slot, val]

// whole number (SubTool id) into slot n
[RoutineDef, zPutI,
	[MemWrite, ZIcpReq, val, 5, slot * 4]
	, slot, val]

// checks reply.bin: zDone = 1 once the answer to zSeq is there, then reads it
[RoutineDef, zReadReply,
	[If, [FileExists, #zRepBin],
		[MemDelete, ZIcpRep]
		[VarSet, zTmp, [MemCreateFromFile, ZIcpRep, #zRepBin]]
		[If, zTmp >= 64,
			[MemRead, ZIcpRep, zTmp, 0, 0]
			[MemRead, ZIcpRep, zTmp2, 0, 4]
			[If, (zTmp == 7002) && (zTmp2 == zSeq),
				[VarSet, zDone, 1]
				[MemRead, ZIcpRep, zStatus, 0, 8]
				[MemRead, ZIcpRep, zId1, 5, 12]
				[MemRead, ZIcpRep, zId2, 5, 16]
				[MemRead, ZIcpRep, zExpPts, 0, 20]
				[Loop, 6,
					[MemRead, ZIcpRep, zTmp, 0, 24 + zJ * 4]
					[VarSet, zEb(zJ), zTmp]
				, zJ]
				[MemRead, ZIcpRep, zSrcN, 0, 48]
				[MemRead, ZIcpRep, zTgtN, 0, 52]
				[MemRead, ZIcpRep, zHasBox, 0, 56]
				[MemRead, ZIcpRep, zTrialR, 0, 60]
				[VarSet, zReuseR, 0]
				[If, zTmp >= 80, [MemRead, ZIcpRep, zReuseR, 0, 64]]
			]
		]
		[MemDelete, ZIcpRep]
	]
	[If, zDone,
		[VarSet, zPath1, ""]
		[VarSet, zPath2, ""]
		[VarSet, zMsg, ""]
		[MemDelete, ZIcpRepT]
		[If, [MemCreateFromFile, ZIcpRepT, #zRepTxt] > 0,
			[VarSet, zOff, [MemReadString, ZIcpRepT, zPath1, 0, 1, 0, 255]]
			[VarSet, zOff, zOff + [MemReadString, ZIcpRepT, zPath2, zOff, 1, 0, 255]]
			[MemReadString, ZIcpRepT, zMsg, zOff, 0, 0, 255]
		]
		[MemDelete, ZIcpRepT]
	]
]

// reads the helper's progress: zClaimed = 1 once it has taken this request
[RoutineDef, zReadProgress,
	[If, [FileExists, #zProgBin],
		[MemDelete, ZIcpProg]
		[If, [MemCreateFromFile, ZIcpProg, #zProgBin] >= 8,
			[MemRead, ZIcpProg, zTmp, 0, 0]
			[If, zTmp == zSeq,
				[VarSet, zClaimed, 1]
				[MemRead, ZIcpProg, zFrac, 0, 4]
			]
		]
		[MemDelete, ZIcpProg]
		[If, zClaimed,
			[MemDelete, ZIcpProgT]
			[If, [MemCreateFromFile, ZIcpProgT, #zProgTxt] > 0,
				[MemReadString, ZIcpProgT, zNote, 0, 1, 0, 200]
			]
			[MemDelete, ZIcpProgT]
		]
	]
]

// writes the request, starts the helper when nobody picks it up, waits for the answer
[RoutineDef, zSend,
	[MemDelete, ZIcpTxt]
	[MemCreate, ZIcpTxt, 600, 0]
	[MemWriteString, ZIcpTxt, #zTxt, 0, 1]
	[MemSaveToFile, ZIcpTxt, #zReqTxt, 1]
	[MemDelete, ZIcpTxt]
	[MemSaveToFile, ZIcpReq, #zReqBin, 1]
	[MemDelete, ZIcpReq]
	[VarSet, zDone, 0]
	[VarSet, zClaimed, 0]
	[VarSet, zLaunched, 0]
	[VarSet, zFail, 0]
	[VarSet, zFrac, 0]
	[VarSet, zNote, "Z-ICP: waiting for the helper..."]
	[VarSet, zStatus, 1]
	[VarSet, zMsg, ""]
	[Loop, 80000,
		[RoutineCall, zReadReply]
		[If, zDone, [LoopExit]]
		[RoutineCall, zReadProgress]
		[If, (zClaimed == 0) && (zNoLaunch == 0),
			// first try: run the starter directly; second try: through Explorer
			[If, (zLaunched == 0) && (zI >= 10),
				[VarSet, zCmd, [StrMerge, #zQ, #zHelper, #zQ]]
				[ShellExecute, #zCmd]
				[VarSet, zLaunched, 1]
				[VarSet, zNote, "Z-ICP: starting the helper (first time takes a few seconds)..."]
			]
			[If, (zLaunched == 1) && (zI >= 240),
				[VarSet, zCmd, [StrMerge, "explorer.exe ", #zQ, #zHelper, #zQ]]
				[ShellExecute, #zCmd]
				[VarSet, zLaunched, 2]
			]
		]
		[If, (zClaimed == 0) && (zI >= 800),
			[VarSet, zFail, 1]
			[LoopExit]
		]
		[If, (zClaimed == 0) && (zNoLaunch == 1) && (zI >= 40),
			[VarSet, zFail, 2]
			[LoopExit]
		]
		[NoteBar, zNote, zFrac]
		[Delay, 0.05]
	, zI]
	[NoteBar, ""]
	[If, zFail == 1,
		[VarSet, zStatus, 1]
		[VarSet, zMsg, "The Z-ICP helper did not start. Run legacy\start_helper.bat in your Z-ICP folder once, then press the button again. (Run install.bat first if you have not.)"]
	]
	[If, zFail == 2,
		[VarSet, zStatus, 0]
		[VarSet, zMsg, "The helper is not running."]
	]
	[If, (zDone == 0) && (zFail == 0),
		[VarSet, zStatus, 1]
		[VarSet, zMsg, "No answer from the Z-ICP helper. See work\legacy\helper.log."]
	]
	[ISet, "ZPlugin:Z-ICP Legacy:Src Pts", zSrcN]
	[ISet, "ZPlugin:Z-ICP Legacy:Tgt Pts", zTgtN]
]

// shows the helper's message: errors always in a dialog; a message starting with ~ is a
// routine success, kept for the note bar (zQuiet) instead of a dialog ("verbose": true in
// config.json makes the helper send everything as dialogs again)
[RoutineDef, zShow,
	[VarSet, zQuiet, ""]
	[If, (zStatus != 1) && ([StrFind, "~", #zMsg] == 0),
		[VarSet, zQuiet, [StrExtract, #zMsg, 1, [StrLength, #zMsg] - 1]]
		[NoteBar, [StrMerge, "Z-ICP: ", #zQuiet]]
	, // else
		[If, (zStatus == 1) || ([StrLength, #zMsg] > 0),
			[MessageOK, #zMsg, #zTitle]
		]
	]
]

// a request that needs nothing but the active SubTool
[RoutineDef, zSimple,
	[RoutineCall, zBegin, action]
	[VarSet, zNoLaunch, 0]
	[RoutineCall, zSend]
	[RoutineCall, zShow]
	[If, (zStatus == 0) && ([StrLength, #zQuiet] == 0),
		[NoteBar, [StrMerge, "Z-ICP: ", #done, "   Source points ", zSrcN, " / Target points ", zTgtN]]
	]
	, action, done]

// ---------------------------------------------------------------------------------------
// ZBrush side of an alignment
// ---------------------------------------------------------------------------------------
// reads bounding box, point count and export scale/offset of the active SubTool into the
// request, starting at slot base (bbox 6, points 1, export 4, export-valid 1)
[RoutineDef, zInfo,
	[Mesh3DGet, 2, 1, , tx1, ty1, tz1, tx2, ty2, tz2]
	[If, (tx1 == 0) && (ty1 == 0) && (tz1 == 0) && (tx2 == 0) && (ty2 == 0) && (tz2 == 0),
		[Mesh3DGet, 2, , , tx1, ty1, tz1, tx2, ty2, tz2]
	]
	[RoutineCall, zPut, base, tx1]
	[RoutineCall, zPut, base + 1, ty1]
	[RoutineCall, zPut, base + 2, tz1]
	[RoutineCall, zPut, base + 3, tx2]
	[RoutineCall, zPut, base + 4, ty2]
	[RoutineCall, zPut, base + 5, tz2]
	[VarSet, zCnt, 0]
	[Mesh3DGet, 0, , , zCnt]
	[RoutineCall, zPut, base + 6, zCnt]
	[RoutineCall, zPut, base + 7, [IGet, "Tool:Export:Scale"]]
	[RoutineCall, zPut, base + 8, [IGet, "Tool:Export:X Offset"]]
	[RoutineCall, zPut, base + 9, [IGet, "Tool:Export:Y Offset"]]
	[RoutineCall, zPut, base + 10, [IGet, "Tool:Export:Z Offset"]]
	[RoutineCall, zPut, base + 11, 1]
	, base]

[RoutineDef, zExport,
	[FileNameSetNext, #path]
	[IPress, "Tool:Export"]
	[FileNameSetNext, ""]
	, path]

// imports reply path 1 over the SubTool with id zId1 and checks it landed where expected
[RoutineDef, zImport,
	[VarSet, zIdx, [SubToolLocate, zId1]]
	[If, zIdx < 0,
		[VarSet, zStatus, 1]
		[VarSet, zMsg, "The SubTool to import into is not in the active tool any more."]
	, // else
		[NoteBar, "Z-ICP: importing...", 0.97]
		[SubToolSelect, zIdx]
		[FileNameSetNext, #zPath1]
		[IPress, "Tool:Import"]
		[FileNameSetNext, ""]
		[IUpdate, 1, 1]
		[VarSet, zWarn, ""]
		[VarSet, zCnt, 0]
		[Mesh3DGet, 0, , , zCnt]
		[If, (zExpPts > 0) && (zCnt != zExpPts),
			[VarSet, zWarn, "WARNING: the point count changed on import. Use Restore Source if it looks wrong."]
		]
		// No bounding box check here: inside a running ZScript, Mesh3DGet still reports the
		// mesh as it was before the import (it looked that way in ZBrush 2027), so it warned wrongly.
		[If, [StrLength, #zWarn] > 0,
			[MessageOK, #zWarn, #zTitle]
		]
	]
]

// Self Test: sends everything this plugin reads from ZBrush to work\legacy\selftest.txt
[RoutineDef, zSelfTest,
	[RoutineCall, zBegin, 20]
	[RoutineCall, zInfo, 10]
	[VarSet, tx1, 0][VarSet, ty1, 0][VarSet, tz1, 0][VarSet, tx2, 0][VarSet, ty2, 0][VarSet, tz2, 0]
	[RoutineCall, zPut, 28, [Mesh3DGet, 2, , , tx1, ty1, tz1, tx2, ty2, tz2]]
	[RoutineCall, zPut, 22, tx1]
	[RoutineCall, zPut, 23, ty1]
	[RoutineCall, zPut, 24, tz1]
	[RoutineCall, zPut, 25, tx2]
	[RoutineCall, zPut, 26, ty2]
	[RoutineCall, zPut, 27, tz2]
	[VarSet, zCnt, 0]
	[RoutineCall, zPut, 29, [Mesh3DGet, 0, , , zCnt]]
	[RoutineCall, zPut, 30, zCnt]
	[RoutineCall, zPut, 31, [SubToolGetActiveIndex]]
	[VarSet, zTmp, [TransposeIsShown]]
	[RoutineCall, zPut, 9, zTmp]
	[TransposeGet, tx1, ty1, tz1, tx2, ty2, tz2, tLen]
	[RoutineCall, zPut, 6, tx1]
	[RoutineCall, zPut, 7, ty1]
	[RoutineCall, zPut, 8, tz1]
	[RoutineCall, zPut, 32, tLen]
	[VarSet, zTxt, [GetActiveToolPath]]
	[VarSet, zNoLaunch, 0]
	[RoutineCall, zSend]
	[RoutineCall, zShow]
]

// one try of an alignment; zStatus 4 afterwards means "binary export failed, try again"
[RoutineDef, zAlignOnce,
	[RoutineCall, zInit]
	[VarSet, zBack, [SubToolGetActiveIndex]]
	// 1. ask the helper which SubTools and where to export (it checks the point pairs first)
	[RoutineCall, zBegin, 10]
	[RoutineCall, zPut, 5, mode]
	[RoutineCall, zPut, 45, [IGet, "ZPlugin:Z-ICP Legacy:Binary Export"]]
	[RoutineCall, zPut, 46, [IGet, "ZPlugin:Z-ICP Legacy:Reuse Target"]]
	[RoutineCall, zPut, 40, [IGet, "ZPlugin:Z-ICP Legacy:Ignore Masked"]]
	[VarSet, zTxt, [GetActiveToolPath]]
	[VarSet, zNoLaunch, 0]
	[RoutineCall, zSend]
	[VarSet, zOk, 0]
	[VarSet, zTrial, 0]
	[If, zStatus == 2,
		[VarSet, zTrial, zTrialR]
		[VarSet, zReuse, zReuseR]
		[VarSet, zAlt, zMsg]
		[VarSet, zSIdx, [SubToolLocate, zId1]]
		[VarSet, zTIdx, [SubToolLocate, zId2]]
		[If, (zSIdx < 0) || (zTIdx < 0),
			[VarSet, zStatus, 1]
			[VarSet, zMsg, "The Source or Target SubTool is not in the active tool any more. Select it and press Set Source / Set Target again."]
		, // else
			[If, zSIdx == zTIdx,
				[VarSet, zStatus, 1]
				[VarSet, zMsg, "Source and Target are the same SubTool."]
			, // else
				[VarSet, zOk, 1]
			]
		]
	]
	[If, zOk,
		// 2. export both (the first binary run also exports the Source as OBJ to compare)
		[RoutineCall, zBegin, 11]
		[RoutineCall, zPut, 5, mode]
		[RoutineCall, zPut, 45, [IGet, "ZPlugin:Z-ICP Legacy:Binary Export"]]
		[NoteBar, "Z-ICP: exporting Target...", 0.02]
		[SubToolSelect, zTIdx]
		[RoutineCall, zInfo, 22]
		// Reuse Target: skip the export when the Target looks exactly as when its file was written
		[VarSet, zCurT(0), tx1]
		[VarSet, zCurT(1), ty1]
		[VarSet, zCurT(2), tz1]
		[VarSet, zCurT(3), tx2]
		[VarSet, zCurT(4), ty2]
		[VarSet, zCurT(5), tz2]
		[VarSet, zCurT(6), zCnt]
		[VarSet, zCurT(7), [IGet, "Tool:Export:Scale"]]
		[VarSet, zCurT(8), [IGet, "Tool:Export:X Offset"]]
		[VarSet, zCurT(9), [IGet, "Tool:Export:Y Offset"]]
		[VarSet, zCurT(10), [IGet, "Tool:Export:Z Offset"]]
		[VarSet, zCurT(11), zId2]
		[VarSet, zSame, 0]
		[If, zReuse,
			[VarSet, zSame, 1]
			[Loop, 12,
				[If, zCurT(zJ) != zLT(zJ), [VarSet, zSame, 0]]
			, zJ]
			[If, [StrLength, #zPath2] != [StrLength, #zLTPath], [VarSet, zSame, 0]]
			[If, [StrFind, #zLTPath, #zPath2] != 0, [VarSet, zSame, 0]]
		]
		[If, zSame,
			[RoutineCall, zPut, 47, 1]
			[NoteBar, "Z-ICP: Target unchanged, export skipped...", 0.03]
		, // else
			[RoutineCall, zExport, #zPath2]
			[Loop, 12, [VarSet, zLT(zJ), zCurT(zJ)], zJ]
			[VarSet, zLTPath, zPath2]
		]
		[NoteBar, "Z-ICP: exporting Source...", 0.05]
		[SubToolSelect, zSIdx]
		[RoutineCall, zInfo, 10]
		[RoutineCall, zExport, #zPath1]
		[If, zTrial,
			[RoutineCall, zExport, #zAlt]
		]
		[VarSet, zTxt, [GetActiveToolPath]]
		[RoutineCall, zPut, 34, [IGet, "ZPlugin:Z-ICP Legacy:ICP Iterations"]]
		[RoutineCall, zPut, 35, [IGet, "ZPlugin:Z-ICP Legacy:Overlap %"]]
		[RoutineCall, zPut, 36, [IGet, "ZPlugin:Z-ICP Legacy:Max Dist %"]]
		[RoutineCall, zPut, 37, [IGet, "ZPlugin:Z-ICP Legacy:Samples K"]]
		[RoutineCall, zPut, 38, [IGet, "ZPlugin:Z-ICP Legacy:Allow Scale"]]
		[RoutineCall, zPut, 39, [IGet, "ZPlugin:Z-ICP Legacy:Pt To Plane"]]
		[RoutineCall, zPut, 40, [IGet, "ZPlugin:Z-ICP Legacy:Ignore Masked"]]
		[RoutineCall, zPutI, 43, zId1]
		[RoutineCall, zPutI, 44, zId2]
		[RoutineCall, zSend]
		// 3. bring the moved Source back
		[If, zStatus == 3,
			[VarSet, zTrial, zTrialR]
			[VarSet, zVerify, zPath2]
			[RoutineCall, zImport]
			// first binary run: export the imported Source again as OBJ, the helper compares
			// it with the OBJ copy of the result and imports that copy if they differ
			[If, zTrial && (zStatus == 3),
				[VarSet, zMsgA, zMsg]
				[RoutineCall, zExport, #zVerify]
				[RoutineCall, zBegin, 13]
				[RoutineCall, zSend]
				[If, zStatus == 3,
					[VarSet, zHasBox, 0]
					[VarSet, zExpPts, 0]
					[RoutineCall, zImport]
				]
				[RoutineCall, zShow]
				[VarSet, zMsg, zMsgA]
				[VarSet, zStatus, 3]
			]
		]
	]
	[SubToolSelect, zBack]
	[If, zStatus == 4,
		[NoteBar, "Z-ICP: binary export does not work here, trying again with OBJ..."]
	, // else
		[RoutineCall, zShow]
		[If, zStatus != 1,
			[If, [StrLength, #zQuiet] > 0,
				[NoteBar, [StrMerge, "Z-ICP: ", #zQuiet, "   Points ", zSrcN, " / ", zTgtN]]
			, // else
				[NoteBar, [StrMerge, "Z-ICP: done.   Source points ", zSrcN, " / Target points ", zTgtN]]
			]
		]
	]
	, mode]

// mode: 1 points, 2 points+ICP, 3 ICP, 4 auto, 5 pick in 3D view, 6 next candidate
[RoutineDef, zAlign,
	[Loop, 2,
		[RoutineCall, zAlignOnce, mode]
		[If, zStatus != 4, [LoopExit]]
	, zK]
	, mode]

[RoutineDef, zRestore,
	[RoutineCall, zInit]
	[VarSet, zBack, [SubToolGetActiveIndex]]
	[RoutineCall, zBegin, 12]
	[VarSet, zNoLaunch, 0]
	[RoutineCall, zSend]
	// no backup copy (the usual case): export the Source as it is now, the helper moves it
	// back by the inverse of the last alignment and sends it to import
	[If, zStatus == 2,
		[VarSet, zSIdx, [SubToolLocate, zId1]]
		[If, zSIdx < 0,
			[VarSet, zStatus, 1]
			[VarSet, zMsg, "The SubTool to restore is not in the active tool any more."]
		, // else
			[VarSet, zAlt, zPath1]
			[RoutineCall, zBegin, 14]
			[SubToolSelect, zSIdx]
			[RoutineCall, zInfo, 10]
			[NoteBar, "Z-ICP: exporting Source...", 0.05]
			[RoutineCall, zExport, #zAlt]
			[RoutineCall, zPutI, 43, zId1]
			[VarSet, zTxt, [GetActiveToolPath]]
			[RoutineCall, zSend]
		]
	]
	[If, zStatus == 3,
		[VarSet, zHasBox, 0]
		[RoutineCall, zImport]
	]
	[SubToolSelect, zBack]
	[RoutineCall, zShow]
]

// Clean Up: the helper says what it would delete, asks, and deletes on OK
[RoutineDef, zCleanUp,
	[RoutineCall, zBegin, 15]
	[RoutineCall, zPut, 5, 0]
	[VarSet, zTxt, [GetActiveToolPath]]
	[VarSet, zNoLaunch, 0]
	[RoutineCall, zSend]
	[If, zStatus == 5,
		[If, [MessageOKCancel, #zMsg, #zTitle] == 1,
			[RoutineCall, zBegin, 15]
			[RoutineCall, zPut, 5, 1]
			[VarSet, zTxt, [GetActiveToolPath]]
			[RoutineCall, zSend]
			[RoutineCall, zShow]
		]
	, // else
		[RoutineCall, zShow]
	]
]

[RoutineDef, zAddPoint,
	[RoutineCall, zBegin, 5]
	[VarSet, zTmp, [TransposeIsShown]]
	[If, zTmp,
		[TransposeGet, tx1, ty1, tz1, tx2, ty2, tz2, tLen]
		[RoutineCall, zPut, 6, tx1]
		[RoutineCall, zPut, 7, ty1]
		[RoutineCall, zPut, 8, tz1]
		[RoutineCall, zPut, 9, 1]
	]
	[VarSet, zNoLaunch, 0]
	[RoutineCall, zSend]
	[RoutineCall, zShow]
	[If, zStatus == 0,
		[NoteBar, [StrMerge, "Z-ICP: point added.   Source points ", zSrcN, " / Target points ", zTgtN]]
	]
]

// ---------------------------------------------------------------------------------------
// palette
// ---------------------------------------------------------------------------------------
[If, [IExists, "ZPlugin:Z-ICP Legacy"], [IClose, "ZPlugin:Z-ICP Legacy"]]
[ISubPalette, "ZPlugin:Z-ICP Legacy"]

[IButton, "ZPlugin:Z-ICP Legacy:1 - Set Source + Target", "Select the scan that should move and press Set Source, then select the reference and press Set Target.", [VarSet, zTmp, 0], 1, 1]
[IButton, "ZPlugin:Z-ICP Legacy:Set Source", "The active SubTool becomes the Source: the mesh that moves.",
	[RoutineCall, zSimple, 2, "Source set (this mesh will move)."]
, 0, .5]
[IButton, "ZPlugin:Z-ICP Legacy:Set Target", "The active SubTool becomes the Target: the reference that stays put.",
	[RoutineCall, zSimple, 3, "Target set (this mesh stays put)."]
, 0, .5]
[IButton, "ZPlugin:Z-ICP Legacy:Swap Source / Target", "Exchange the two roles and keep the picked points.",
	[RoutineCall, zSimple, 4, "Source and Target swapped."]
, 0, 1]

[IButton, "ZPlugin:Z-ICP Legacy:2a - Same Scale - Auto Align", "Both scans have the same size: no points to pick.", [VarSet, zTmp, 0], 1, 1]
[IButton, "ZPlugin:Z-ICP Legacy:Auto Align", "Find the Source's pose on the Target by itself (no scaling), then refine with ICP.",
	[RoutineCall, zAlign, 4]
, 0, .5]
[IButton, "ZPlugin:Z-ICP Legacy:Next Candidate", "Try Auto Align's next most likely pose (symmetric shapes).",
	[RoutineCall, zAlign, 6]
, 0, .5]

[IButton, "ZPlugin:Z-ICP Legacy:2b - Other Scale - Points", "Sizes differ, or Auto Align fails: pick 3 or more matching landmarks, then Points + ICP.", [VarSet, zTmp, 0], 1, 1]
[IButton, "ZPlugin:Z-ICP Legacy:Pick In 3D View", "Open both scans in their own window: Shift+click a spot on the Source, then the same spot on the Target, 3+ times, then close the window.",
	[RoutineCall, zAlign, 5]
, 0, 1]
[IButton, "ZPlugin:Z-ICP Legacy:Pick Mode", "Switch to Move with the action line, used to pick landmarks.",
	[IPress, "Transform:Move"]
	[MessageOK, "Pick mode. 1: select the Source or Target SubTool. 2: click-drag a short line that STARTS on the landmark. 3: press Add Point. Same landmarks, same order on both, 3 or more. Gizmo shows? Press Y. Done? Draw Mode or Q.", "Z-ICP Legacy"]
, 0, .5]
[IButton, "ZPlugin:Z-ICP Legacy:Draw Mode", "Back to Draw mode for sculpting and masking (same as Q).",
	[IPress, "Transform:Draw"]
, 0, .5]
[IButton, "ZPlugin:Z-ICP Legacy:Add Point", "Store the START of the action line as the next landmark of the active SubTool.",
	[RoutineCall, zAddPoint]
, 0, .5]
[IButton, "ZPlugin:Z-ICP Legacy:Undo Point", "Remove the last landmark of the active SubTool.",
	[RoutineCall, zSimple, 6, "last point removed."]
, 0, .5]
[ISlider, "ZPlugin:Z-ICP Legacy:Src Pts", 0, 1, 0, 99, "Landmarks picked on the Source (display only).", [VarSet, zTmp, 0], 0, .5]
[ISlider, "ZPlugin:Z-ICP Legacy:Tgt Pts", 0, 1, 0, 99, "Landmarks picked on the Target (display only).", [VarSet, zTmp, 0], 0, .5]
[IButton, "ZPlugin:Z-ICP Legacy:Clear Points", "Remove all landmarks on both SubTools.",
	[RoutineCall, zSimple, 7, "all points cleared."]
, 0, 1]
[IButton, "ZPlugin:Z-ICP Legacy:Align Points", "Move the Source so its landmarks land on the Target's.",
	[RoutineCall, zAlign, 1]
, 0, .5]
[IButton, "ZPlugin:Z-ICP Legacy:Points + ICP", "Point pairs, then ICP refinement.",
	[RoutineCall, zAlign, 2]
, 0, .5]

[IButton, "ZPlugin:Z-ICP Legacy:3 - Fine Tune", "ICP Refine tightens an alignment that is already close. Restore Source steps back.", [VarSet, zTmp, 0], 1, 1]
[IButton, "ZPlugin:Z-ICP Legacy:ICP Refine", "Refine the Source's current position with ICP (must already be roughly aligned).",
	[RoutineCall, zAlign, 3]
, 0, .5]
[IButton, "ZPlugin:Z-ICP Legacy:Restore Source", "Put the Source back where it was before the last alignment (up to 20 steps).",
	[RoutineCall, zRestore]
, 0, .5]

[IButton, "ZPlugin:Z-ICP Legacy:Settings", "These apply to Auto Align, Points + ICP and ICP Refine.", [VarSet, zTmp, 0], 1, 1]
[ISwitch, "ZPlugin:Z-ICP Legacy:Allow Scale", 1, "Point pairs and ICP may also change the Source's size. Auto Align never does.", [VarSet, zTmp, 0], [VarSet, zTmp, 0], 0, .5]
[ISwitch, "ZPlugin:Z-ICP Legacy:Pt To Plane", 1, "Point-to-plane ICP (default). Off for very noisy scans.", [VarSet, zTmp, 0], [VarSet, zTmp, 0], 0, .5]
[ISwitch, "ZPlugin:Z-ICP Legacy:Ignore Masked", 1, "ICP skips masked areas on both SubTools. With OBJ export a mask only comes along on a SubTool that has polypaint.", [VarSet, zTmp, 0], [VarSet, zTmp, 0], 0, .5]
[ISwitch, "ZPlugin:Z-ICP Legacy:Binary Export", 1, "Exchange meshes as binary GoZ instead of OBJ text: much faster on big scans. Checked against OBJ on first use and switched off by itself if it does not work. Toggle off and on to re-check.", [VarSet, zTmp, 0], [VarSet, zTmp, 0], 0, .5]
[ISwitch, "ZPlugin:Z-ICP Legacy:Reuse Target", 1, "Skip exporting the Target when its point count, size and export settings are unchanged since the last run. Only when Ignore Masked is off (or for point pairs). Turn off for one run after sculpting the Target.", [VarSet, zTmp, 0], [VarSet, zTmp, 0], 0, .5]
[ISlider, "ZPlugin:Z-ICP Legacy:ICP Iterations", 60, 1, 5, 300, "Maximum ICP iterations (stops earlier when converged).", [VarSet, zTmp, 0], 0, 1]
[ISlider, "ZPlugin:Z-ICP Legacy:Overlap %", 80, 1, 10, 100, "How much of the Source is expected to overlap the Target.", [VarSet, zTmp, 0], 0, 1]
[ISlider, "ZPlugin:Z-ICP Legacy:Max Dist %", 3, .1, 0, 30, "Ignore matches farther apart than this % of the Target's size. 0 = no limit.", [VarSet, zTmp, 0], 0, 1]
[ISlider, "ZPlugin:Z-ICP Legacy:Samples K", 50, 1, 5, 500, "Thousands of Source points sampled for ICP.", [VarSet, zTmp, 0], 0, 1]

[IButton, "ZPlugin:Z-ICP Legacy:Help", "The helper starts by itself on the first press and stops a few seconds after ZBrush closes.", [VarSet, zTmp, 0], 1, 1]
[IButton, "ZPlugin:Z-ICP Legacy:Check Helper", "Start the helper if needed and show its version.",
	[RoutineCall, zSimple, 1, "helper OK."]
, 0, .5]
[IButton, "ZPlugin:Z-ICP Legacy:Self Test", "Write what the plugin reads from ZBrush to work\legacy\selftest.txt (for bug reports).",
	[RoutineCall, zSelfTest]
, 0, .5]
[IButton, "ZPlugin:Z-ICP Legacy:Clean Up", "Delete the exports Z-ICP keeps in the Z-ICP folder next to this ZTL (Target copy for Reuse Target, leftovers, backups). Asks first. Restore Source keeps working.",
	[RoutineCall, zCleanUp]
, 0, .5]
[IButton, "ZPlugin:Z-ICP Legacy:Stop Helper", "Stop the helper now (it also stops by itself after ZBrush closes).",
	[RoutineCall, zBegin, 99]
	[VarSet, zNoLaunch, 1]
	[RoutineCall, zSend]
	[RoutineCall, zShow]
	[VarSet, zNoLaunch, 0]
, 0, .5]
