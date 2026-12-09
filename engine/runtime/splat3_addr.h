// Splatoon 3: what the runtime knows of one game build (recomp/targets.py), one row per build: offsets in the game's
// main module, the offsets of the game's structures that moved between builds, and the tag its RomFS names carry. What
// each offset is: scene_start.c (the boot choice, the scene states), auto_match.c (the session search, the room screen,
// the room's net states, the rule names, the match's record), mouse_native.c (the gyro tuning switch) and
// input_first.c (the gyro processor).
// A new build's row is carried from a known one with tools/port_offsets.py, which matches the two builds' code; a
// structure offset is read from the code that uses it in each build (the readers and writers the comments name).
#ifndef SPLAT3_ADDR_H
#define SPLAT3_ADDR_H

#include <stdint.h>

typedef struct {
    const char *target;                // the target's name (rt_target.name)
    // scene_start.c
    uint64_t boot_choice;              // the function that picks the first scene
    uint64_t request_scene;            // scene request (scene manager, const char *const *name, flags)
    uint64_t boot_plaza_call;          // bl request_scene ("Plaza") in the boot choice
    uint64_t boot_playermake_call;     // bl request_scene ("PlayerMake") in the boot choice
    uint64_t scene_states;             // data: the scene states' holder
    // auto_match.c
    uint64_t pia_browse_done;          // BrowseSessionJob::CompleteProcess
    uint64_t net_browse;               // the game's network system: browse
    uint64_t save_holder;              // data: the save data object's pointer
    uint64_t room_commit;              // the room screen's commit (x0 the screen)
    uint64_t room_screen;              // the room screen's update
    uint64_t net_versus_out, net_versus_in;                      // VersusPrivateSettingNetState serialize / deserialize
    uint64_t net_common_out, net_common_in, net_common_in_b;     // CommonPrivateSettingNetState; _b: through its second base
    uint64_t rule_names;               // read-only data: the VersusRule enum's text
    // mouse_native.c (0: the build has no row for it, native mouse aiming stays off)
    uint64_t gyro_tuning;              // data: the game's gyro tuning switches
    uint64_t gyro_attitude_load;       // the gyro processor's ldrb of the switch that hands out the newest attitude
    uint64_t pitch_curve;              // the player camera's map from a tilt in degrees to its pitch, -1 to 1
    uint64_t camera_pose;              // the player camera's position and target for a pitch of -1 to 1
    // input_first.c (0: the build has no row for it, input first leaves the gyro processor where the game runs it)
    uint64_t gyro_processor;           // the gyro processor's frame update (x0 its object), a component of a late job
    // RomFS: the build's tag in the names of versioned files (RSDB/<table>.Product.<tag>.rstbl.byml.zs,
    // Mals/<language>.Product.<tag>.sarc.zs)
    const char *romfs_tag;
    // auto_match.c (0: the build has no row for them, the flow waits a fixed time for the lobby instead)
    uint64_t lobby_update;             // the local lobby's sequence: its frame update (x0 the sequence)
    uint64_t lobby_window;             // data: -> -> the system windows' state (+0x40, +0x1881: a window is up)
    uint64_t lobby_messages;           // data: -> the lobby's pending messages (+0x28: their count)
    uint64_t lobby_menu;               // the lobby menu's frame update (x0 the menu)
    uint64_t create_dialog;            // the session creation dialog's frame update
    uint64_t join_dialog;              // the dialog of a listed session (join)'s frame update
    int32_t lobby_creating;            // the lobby sequence's state (u32 +0x30) while it creates a session
    int32_t lobby_joining;             // the same while it joins one
    // Structures whose layout changed between builds (0: unknown for the build; what needs it stays off)
    uint64_t plaza_state;              // scene states (scene_start.c scene_state): the plaza's state
    uint64_t lobby_state;              // scene states: the local lobby's state ({+0x30 IsLan}, the record at +0x40)
    uint64_t lobby_abandoned;          // the local lobby's state: IsLastVersusAbandoned (u8)
    uint64_t save_rule;                // the save data object: -> {+4 rule}
    uint64_t rec_my_index;             // the match's record: MyPersonalIndex (s32), its last field
    uint64_t person_size;              // the match's record: the bytes of one player's entry
    uint64_t person_result;            // a player's entry: its Result (KillNum +0x70 ... IsDisconnectedPlayer +0x84)
    uint64_t person_index;             // a player's entry: PlayerIndex (s32)
} Splat3Addr;

// The running target's row, or NULL when the target is not a Splatoon 3 build with a row.
const Splat3Addr *splat3_addr(void);
// The running target's RomFS tag, "" without a row (no versioned file is found then)
const char *splat3_romfs_tag(void);

#endif
