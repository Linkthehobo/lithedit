#pragma once

#include "imgui.h"

namespace editor_ui_detail::icon {
inline constexpr char Save[] = u8"\ue14d";
inline constexpr char Undo2[] = u8"\ue2a1";
inline constexpr char Redo2[] = u8"\ue2a0";
inline constexpr char MousePointer2[] = u8"\ue1c3";
inline constexpr char Move[] = u8"\ue121";
inline constexpr char RotateCw[] = u8"\ue149";
inline constexpr char Scaling[] = u8"\ue2ec";
inline constexpr char Grid3x3[] = u8"\ue0e9";
inline constexpr char Layers[] = u8"\ue529";
inline constexpr char Sun[] = u8"\ue178";
inline constexpr char Eye[] = u8"\ue0ba";
inline constexpr char EyeOff[] = u8"\ue0bb";
inline constexpr char Camera[] = u8"\ue064";
inline constexpr char TriangleAlert[] = u8"\ue193";
inline constexpr char RefreshCw[] = u8"\ue145";
inline constexpr char Globe[] = u8"\ue0e8";
inline constexpr char BrickWall[] = u8"\ue581";
inline constexpr char Armchair[] = u8"\ue2c0";
inline constexpr char Lightbulb[] = u8"\ue1c2";
inline constexpr char Volume2[] = u8"\ue1ab";
inline constexpr char Flag[] = u8"\ue0d1";
inline constexpr char User[] = u8"\ue19f";
inline constexpr char Box[] = u8"\ue061";
inline constexpr char Folder[] = u8"\ue0d7";
inline constexpr char Lock[] = u8"\ue10b";
inline constexpr char LockOpen[] = u8"\ue10c";
inline constexpr char Check[] = u8"\ue06c";
inline constexpr char Image[] = u8"\ue0f6";

inline constexpr char ChevronDown[] = u8"\ue06d";

inline constexpr ImWchar Ranges[] = {
    0xe061, 0xe061, // Box
    0xe064, 0xe064, // Camera
    0xe06c, 0xe06c, // Check
    0xe06d, 0xe06d, // ChevronDown
    0xe0ba, 0xe0ba, // Eye
    0xe0bb, 0xe0bb, // EyeOff
    0xe0d1, 0xe0d1, // Flag
    0xe0d7, 0xe0d7, // Folder
    0xe0e8, 0xe0e8, // Globe
    0xe0e9, 0xe0e9, // Grid3x3
    0xe0f6, 0xe0f6, // Image
    0xe10b, 0xe10b, // Lock
    0xe10c, 0xe10c, // LockOpen
    0xe121, 0xe121, // Move
    0xe145, 0xe145, // RefreshCw
    0xe149, 0xe149, // RotateCw
    0xe14d, 0xe14d, // Save
    0xe178, 0xe178, // Sun
    0xe193, 0xe193, // TriangleAlert
    0xe19f, 0xe19f, // User
    0xe1ab, 0xe1ab, // Volume2
    0xe1c2, 0xe1c2, // Lightbulb
    0xe1c3, 0xe1c3, // MousePointer2
    0xe2a0, 0xe2a0, // Redo2
    0xe2a1, 0xe2a1, // Undo2
    0xe2c0, 0xe2c0, // Armchair
    0xe2ec, 0xe2ec, // Scaling
    0xe529, 0xe529, // Layers
    0xe581, 0xe581, // BrickWall
    0
};
}
