// Splatoon 3's main offsets per game build (splat3_addr.h). The 11.2.0 row was measured on that build (scene_start.c,
// auto_match.c); the 11.3.0 row is the 11.2.0 one carried by tools/port_offsets.py: every code offset lies in a run of
// thousands of instructions equal to 11.2.0's but for their targets, the callers of the function entries agree, and
// every adrp pair that formed a data address in 11.2.0 forms the new one in 11.3.0. The gyro tuning and camera offsets
// (mouse_native.c), the gyro processor (input_first.c) and the lobby's sequence, menu and dialogs (auto_match.c) were
// found in 11.3.0 and are not carried to 11.2.0, whose row leaves them 0. The RomFS tag is the one in the names of the build's own RSDB and Mals files.
// The structure offsets were measured on 11.2.0; 11.3.0's code that reads and writes them is 11.2.0's (the same runs).
//
// The 12.0.1 row is the 11.3.0 one carried by tools/port_offsets.py, certain for every offset but five, which other
// evidence fixes: the boot choice's two calls (certain) call request_scene's carried place, as do 58 of its other
// callers (the two that differ were carried by runs of 1 and 3 instructions, in code that changed); room_commit's run
// is 23 instructions, one short of certain, and its 4 callers, carried with certainty, call it; lobby_update is slot 5
// of a vtable whose 5 slots with certain functions all hold those functions in 12.0.1; join_dialog's code changed: the
// dialog setup that registers it beside a state function carried with certainty registers the 12.0.1 function in its
// place, where the run of the function before it ends; lobby_window is formed by 276 carried adrp pairs, the 2 that
// give other addresses were carried by runs of 3 instructions. The structures moved in 12.0.1, read from the code that
// uses them in both builds (functions of the same length, compared instruction by instruction): the scene states'
// plaza and lobby entries (the boot choice, the plaza's entry after a network error, the local lobby's LAN switch),
// IsLastVersusAbandoned (the lobby state's serializers), the save's rule pointer (the room screen's commit, the room's
// update; every one of the 33 adrp pairs of the save holder that reached it), the record's MyPersonalIndex and the
// player entry's size (the record's reader), a player's Result and PlayerIndex (a player's reader: its UserSetting
// grew by 0x48 at +0x960, after the name, team, weapon and gear). The lobby sequence has one more state in 12.0.1:
// of the 13 states its code sets, 1 to 5 are 11.3.0's and the 8 from 11 up are one higher, as are the two it compares
// with above 5 (27 and 28); measured in a scripted 1v1: 3 idle, 17 searching, 18 creating, 21 joining (11.3.0: 16,
// 17, 20). The lobby menu's states did not move.
#include <string.h>

#include "host.h"
#include "splat3_addr.h"

static const Splat3Addr rows[] = {
    {.target = "splatoon3-v1120",
     .boot_choice = 0x375338c, .request_scene = 0x3d2f440, .boot_plaza_call = 0x37534c0,
     .boot_playermake_call = 0x3753478, .scene_states = 0x60f24e0,
     .pia_browse_done = 0x974f10, .net_browse = 0x44ea9f0, .save_holder = 0x6097e78,
     .room_commit = 0x38f9930, .room_screen = 0x38f7ff0,
     .net_versus_out = 0x3d7c6f8, .net_versus_in = 0x3d7c844,
     .net_common_out = 0x3d7cda4, .net_common_in = 0x3d7ced4, .net_common_in_b = 0x3d7cf68,
     .rule_names = 0x4f30499, .romfs_tag = "b20", .lobby_creating = 17, .lobby_joining = 20,
     .plaza_state = 0x6658, .lobby_state = 0x6678, .lobby_abandoned = 0xac08, .save_rule = 0x219070,
     .rec_my_index = 0x7900, .person_size = 0xe60, .person_result = 0xa58, .person_index = 0xe50},
    {.target = "splatoon3-v1130",
     .boot_choice = 0x3753ccc, .request_scene = 0x3d2fd80, .boot_plaza_call = 0x3753e00,
     .boot_playermake_call = 0x3753db8, .scene_states = 0x60f34f0,
     .pia_browse_done = 0x974f10, .net_browse = 0x44eb360, .save_holder = 0x6098e88,
     .room_commit = 0x38fa270, .room_screen = 0x38f8930,
     .net_versus_out = 0x3d7d038, .net_versus_in = 0x3d7d184,
     .net_common_out = 0x3d7d6e4, .net_common_in = 0x3d7d814, .net_common_in_b = 0x3d7d8a8,
     .rule_names = 0x4f31499, .lobby_update = 0x38aa030, .lobby_window = 0x5f22a98, .lobby_messages = 0x604cc90, .lobby_menu = 0x391e480,
     .create_dialog = 0x38cc3d0, .join_dialog = 0x38d29b4,
     .gyro_tuning = 0x60c1df8, .gyro_attitude_load = 0x2afb014,
     .pitch_curve = 0x28fba70, .camera_pose = 0x28eb664, .gyro_processor = 0x2afaf6c, .romfs_tag = "b30",
     .lobby_creating = 17, .lobby_joining = 20,
     .plaza_state = 0x6658, .lobby_state = 0x6678, .lobby_abandoned = 0xac08, .save_rule = 0x219070,
     .rec_my_index = 0x7900, .person_size = 0xe60, .person_result = 0xa58, .person_index = 0xe50},
    {.target = "splatoon3-v1201",
     .boot_choice = 0x375b15c, .request_scene = 0x3d3ca20, .boot_plaza_call = 0x375b290,
     .boot_playermake_call = 0x375b248, .scene_states = 0x61025e8,
     .pia_browse_done = 0x975220, .net_browse = 0x44f83d0, .save_holder = 0x60a7ea8,
     .room_commit = 0x39059b0, .room_screen = 0x3904070,
     .net_versus_out = 0x3d89cd8, .net_versus_in = 0x3d89e24,
     .net_common_out = 0x3d8a384, .net_common_in = 0x3d8a4b4, .net_common_in_b = 0x3d8a548,
     .rule_names = 0x4f3e53c, .lobby_update = 0x38b34e0, .lobby_window = 0x5f31c90, .lobby_messages = 0x605bc90, .lobby_menu = 0x392a5c0,
     .create_dialog = 0x38d66b0, .join_dialog = 0x38dd494,
     .gyro_tuning = 0x60d0e18, .gyro_attitude_load = 0x2afb824,
     .pitch_curve = 0x28fc170, .camera_pose = 0x28ebd64, .gyro_processor = 0x2afb77c, .romfs_tag = "c00",
     .lobby_creating = 18, .lobby_joining = 21,
     .plaza_state = 0x6928, .lobby_state = 0x6948, .lobby_abandoned = 0xaf68, .save_rule = 0x223930,
     .rec_my_index = 0x7b40, .person_size = 0xea8, .person_result = 0xaa0, .person_index = 0xe98},
};

const Splat3Addr *splat3_addr(void) {
    if (rt_target.family != RT_GAME_SPLATOON3 || !rt_target.name) return NULL;
    for (size_t i = 0; i < sizeof rows / sizeof *rows; i++)
        if (!strcmp(rows[i].target, rt_target.name)) return &rows[i];
    return NULL;
}

const char *splat3_romfs_tag(void) {
    const Splat3Addr *a = splat3_addr();
    return a ? a->romfs_tag : "";
}
