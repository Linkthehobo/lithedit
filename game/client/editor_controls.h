#pragma once

#include <windows.h>

namespace editor_controls
{
struct Binding
{
    const char* action;
    const char* shortcut;
    int key = 0;
};

inline constexpr Binding Select{"Select tool", "Q", 'Q'};
inline constexpr Binding Move{"Move tool", "W", 'W'};
inline constexpr Binding Rotate{"Rotate tool", "E", 'E'};
inline constexpr Binding Scale{"Scale tool", "R", 'R'};
inline constexpr Binding Undo{"Undo", "Ctrl+Z", 'Z'};
inline constexpr Binding Redo{"Redo", "Ctrl+Y", 'Y'};
inline constexpr Binding Save{"Save and rebuild", "Ctrl+S", 'S'};
inline constexpr Binding Duplicate{"Duplicate", "Ctrl+W", Move.key};
inline constexpr Binding Delete{"Delete", "Delete", VK_DELETE};
inline constexpr Binding Floor{"Snap to floor", "End", VK_END};
inline constexpr Binding Find{"Search Outliner", "Ctrl+F", 'F'};
inline constexpr Binding Focus{"Focus selection", "F", Find.key};
inline constexpr Binding Game{"Toggle Game View", "G", 'G'};
inline constexpr Binding Help{"Toggle Help", "F1", VK_F1};
inline constexpr Binding Screenshot{"Screenshot", "F12", VK_F12};
inline constexpr Binding Raise{"Raise one grid step", "PgUp", VK_PRIOR};
inline constexpr Binding Lower{"Lower one grid step", "PgDn", VK_NEXT};
inline constexpr Binding Smaller{"Smaller grid step", "[", VK_OEM_4};
inline constexpr Binding Larger{"Larger grid step", "]", VK_OEM_6};
inline constexpr Binding Clear{"Clear selection or search", "Esc", VK_ESCAPE};
inline constexpr Binding Pick{"Select in viewport or Outliner", "Left click", VK_LBUTTON};
inline constexpr Binding Face{"Toggle brush or face picking", "Toolbar: Brush / Face"};
inline constexpr Binding Grid{"Change grid step", "[ / ] or Grid menu"};

inline constexpr Binding All[] = {
    {"Fly", "Hold right mouse + WASD"},
    {"Fly down / up", "Right mouse + Q / E"},
    {"Flight speed / boost", "Right mouse + wheel / Shift"},
    Pick, {"Toggle a brush or object in the selection", "Ctrl+click away from gizmo handles"},
    {"Select an Outliner range", "Shift+click"}, Clear, Find, Focus, Face,
    Select, Move, Rotate, Scale, Grid, Raise, Lower,
    {"Move along an axis / plane", "Drag arrow / square"},
    {"Rotate using the toolbar snap", "Drag ring"},
    {"Scale using the toolbar snap", "Drag axis / centre box"},
    {"Cancel gizmo drag", "Esc / right click"},
    {"Duplicate with offset", "Alt+drag Move handle"},
    Floor, Duplicate, {"Copy / Paste", "Ctrl+C / Ctrl+V"},
    {"Hide / Unhide all / Isolate", "H / Alt+H / Shift+H"}, Delete, Game, Undo, Redo, Save,
    {"Place a box", "Add > Box"},
    {"Apply a Details position", "Enter or Apply position"},
    {"Find a face texture", "Eyedropper"},
    {"Apply the selected texture", "Double-click or Apply"},
    {"Show Outliner / Textures", "View menu"},
    {"Show markers / outlines", "View menu"},
    {"Open viewport context menu", "Right click without flying"},
    {"Set camera bookmark", "Ctrl+0-9"},
    {"Jump to camera bookmark", "0-9"},
    {"Rename selected Outliner row", "F2 / double-click name"},
    {"Snap moved objects to the surface below", "Toolbar > Surface Snapping"},
    {"Change preview season", "View > Season"},
    {"Pick or drag a recently placed entry", "Content Browser > Recent"},
    Screenshot, Help,
};

inline constexpr int Keys[] = {Pick.key, Floor.key, Delete.key, Raise.key, Lower.key,
    Undo.key, Redo.key, Save.key, Clear.key, Focus.key, Smaller.key, Larger.key,
    Help.key, Screenshot.key, Move.key, Select.key, Game.key, Rotate.key, Scale.key, 'C', 'V', 'H'};
}
