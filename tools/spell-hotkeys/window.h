// The window that shows which spell is on which button, and the arranging of its spots. No game code in it:
// plugin.cpp draws the picture into the game's menus, tools/tests/test_spell_hotkeys.cpp checks it and writes it
// as an SVG file.
//
// Playing: top right, one tile per button. Until the player arranges them, the buttons stand in a list by key.
// Magic menu: Home, or a click on the window, starts arranging. Then a press of a mouse button puts that button in
// the marked spot and marks the next one, so pressing them row by row copies the mouse.
// Spots are numbered row by row, so another number of columns moves them the way words move in a narrower column.
#pragma once

#include <algorithm>
#include <cstdint>
#include <string>
#include <vector>

#include "hotkeys.h"

namespace hotkeys {

constexpr int kUsualColumns = 3, kMostColumns = 6;
constexpr int kUsualSpots = 12, kMostSpots = 36, kMostRows = 12;  // a thumb grid has 12 buttons

// Keyboard keys used while arranging. None of them can hold a spell.
constexpr Key kEscape = 0x01, kBackspace = 0x0E, kTab = 0x0F, kEnter = 0x1C, kHome = 0xC7, kUp = 0xC8, kPageUp = 0xC9,
              kLeft = 0xCB, kRight = 0xCD, kDown = 0xD0, kPageDown = 0xD1, kDelete = 0xD3;

inline Key KeyNamed(const std::string& name) {
    for (Key key = 1; key < kMouse + 16; key++)
        if (!name.empty() && KeyName(key) == name) return key;
    return 0;
}

// ---------------------------------------------------------------- which button sits where

class Arrangement {
public:
    int Columns() const { return columns_; }
    int Most() const { return (std::min)(kMostSpots, kMostRows * columns_); }
    bool Empty() const { return spots_.empty(); }
    int Used() const { return static_cast<int>(spots_.size()); }  // spots up to the last one with a button
    Key At(int spot) const { return spot >= 0 && spot < Used() ? spots_[spot] : 0; }
    int Find(Key key) const {
        const auto at = std::find(spots_.begin(), spots_.end(), key);
        return key && at != spots_.end() ? static_cast<int>(at - spots_.begin()) : -1;
    }
    // The button that was there goes where this one came from.
    void Put(Key key, int spot) {
        if (!CanHoldSpell(key) || spot < 0 || spot >= Most()) return;
        const int from = Find(key);
        if (spot >= Used()) spots_.resize(spot + 1);
        if (from >= 0) spots_[from] = spots_[spot];
        spots_[spot] = key;
        Trim();
    }
    void Clear(int spot) {
        if (At(spot)) spots_[spot] = 0;
        Trim();
    }
    void SetColumns(int columns) {
        const int fewest = (Used() + kMostRows - 1) / kMostRows;
        columns_ = (std::max)((std::max)(1, fewest), (std::min)(columns, kMostColumns));
    }

    // The player's file. Names, not numbers: it can be read and mended by hand.
    std::string ToText() const {
        std::string text = "; Spell Hotkeys: where each button sits in the window, row by row (empty = no button there).\n"
                           "; Written by the game. To change it, open the magic menu and press Home.\n"
                           "columns = " + std::to_string(columns_) + "\nspots = ";
        for (int i = 0; i < Used(); i++) text += (i ? ", " : "") + KeyName(spots_[i]);
        return text + "\n";
    }
    static Arrangement FromText(const std::string& text) {
        Arrangement read;
        for (size_t at = 0; at < text.size();) {
            const size_t end = (std::min)(text.find('\n', at), text.size()), is = text.find('=', at);
            const std::string line = Bare(text.substr(at, end - at));
            const std::string value = is < end ? text.substr(is + 1, end - is - 1) : "";
            at = end + 1;
            if (line.compare(0, 7, "columns") == 0) {
                const int columns = atoi(value.c_str());
                read.SetColumns(columns ? columns : kUsualColumns);
            }
            if (line.compare(0, 5, "spots") != 0) continue;
            int spot = 0;
            for (size_t from = 0; from <= value.size(); spot++) {
                const size_t comma = (std::min)(value.find(',', from), value.size());
                const Key key = KeyNamed(Bare(value.substr(from, comma - from)));
                if (key && read.Find(key) < 0) read.Put(key, spot);
                from = comma + 1;
            }
        }
        return read;
    }
    bool operator==(const Arrangement& other) const { return columns_ == other.columns_ && spots_ == other.spots_; }

private:
    int columns_ = kUsualColumns;
    std::vector<Key> spots_;  // 0 = no button; the last one is never 0

    void Trim() {
        while (!spots_.empty() && !spots_.back()) spots_.pop_back();
    }
    static std::string Bare(const std::string& text) {
        const size_t first = text.find_first_not_of(" \t\r\n"), last = text.find_last_not_of(" \t\r\n");
        return first == std::string::npos ? "" : text.substr(first, last - first + 1);
    }
};

// ---------------------------------------------------------------- arranging, in the magic menu

class Arranger {
public:
    bool On() const { return on_; }
    int Marked() const { return marked_; }
    void Start(const Arrangement& spots) {
        on_ = true, marked_ = 0;
        for (int i = 0; i < kUsualSpots; i++)
            if (!spots.At(i)) { marked_ = i; break; }
    }
    void Stop() { on_ = false; }
    void Mark(const Arrangement& spots, int spot) { marked_ = (std::max)(0, (std::min)(spot, spots.Most() - 1)); }

    int Rows(const Arrangement& spots) const {
        const int shown = (std::max)((std::max)(kUsualSpots, spots.Used()), marked_ + 1);
        return (shown + spots.Columns() - 1) / spots.Columns();
    }

    // A key goes down while arranging. True when a spot changed.
    bool OnKey(Arrangement& spots, Key key) {
        const Arrangement before = spots;
        const int columns = spots.Columns();
        switch (key) {
        case kHome: case kEscape: case kTab: case kEnter: on_ = false; break;
        case kLeft: Mark(spots, marked_ - 1); break;
        case kRight: Mark(spots, marked_ + 1); break;
        case kUp: if (marked_ >= columns) Mark(spots, marked_ - columns); break;
        case kDown: if (marked_ + columns < spots.Most()) Mark(spots, marked_ + columns); break;
        case kPageUp: spots.SetColumns(columns + 1), Mark(spots, marked_); break;
        case kPageDown: spots.SetColumns(columns - 1), Mark(spots, marked_); break;
        case kDelete: case kBackspace: spots.Clear(marked_); break;
        default:
            if (!CanHoldSpell(key)) break;
            const int spotsShown = Rows(spots) * columns;
            spots.Put(key, marked_);
            if (marked_ + 1 < spotsShown) Mark(spots, marked_ + 1);  // never past the last row by itself
        }
        return !(spots == before);
    }

private:
    bool on_ = false;
    int marked_ = 0;
};

// ---------------------------------------------------------------- what the window shows

struct Tile {
    enum Look { Blank, NoSpell, Spell, InHand, Casting };
    int row = 0, column = 0, spot = -1;
    Key key = 0;
    std::string name, hand;
    Look look = Blank;
};

inline Tile TileOf(Game& game, const Hotkeys& keys, Key key) {
    Tile tile;
    tile.key = key;
    const auto found = keys.All().find(key);
    if (found == keys.All().end()) {
        tile.look = key ? Tile::NoSpell : Tile::Blank;
        return tile;
    }
    const FormId form = found->second.form;
    const Kind kind = game.KindOf(form);
    const bool left = kind == Kind::Spell && found->second.left;
    tile.name = game.NameOf(form);
    tile.hand = kind == Kind::Spell ? left ? "left" : "right" : kind == Kind::TwoHandedSpell ? "both" : "";
    if (kind == Kind::NotMagic || !game.Knows(form)) tile.look = Tile::NoSpell;
    else if (keys.IsCasting(key)) tile.look = Tile::Casting;
    else tile.look = game.Holds(form, kind == Kind::Voice ? Hand::Voice : left ? Hand::Left : Hand::Right) ? Tile::InHand : Tile::Spell;
    return tile;
}

// Buttons with a spell that have no spot, by key.
inline std::vector<Key> WithoutSpot(const Hotkeys& keys, const Arrangement& spots) {
    std::vector<Key> found;
    for (const auto& entry : keys.All())
        if (spots.Find(entry.first) < 0) found.push_back(entry.first);
    return found;
}

// While playing: the arranged buttons without the empty rows and columns around them, then the rest. Nothing at all
// when no button has a spell.
inline std::vector<Tile> TilesToPlay(Game& game, const Hotkeys& keys, const Arrangement& spots) {
    std::vector<Tile> tiles;
    if (keys.All().empty()) return tiles;
    int top = kMostSpots, left = kMostColumns, bottom = -1, right = -1;
    for (int i = 0; i < spots.Used(); i++) {
        if (!spots.At(i)) continue;
        const int row = i / spots.Columns(), column = i % spots.Columns();
        top = (std::min)(top, row), left = (std::min)(left, column);
        bottom = (std::max)(bottom, row), right = (std::max)(right, column);
    }
    for (int i = 0; i < spots.Used(); i++) {
        if (!spots.At(i)) continue;
        tiles.push_back(TileOf(game, keys, spots.At(i)));
        tiles.back().row = i / spots.Columns() - top, tiles.back().column = i % spots.Columns() - left, tiles.back().spot = i;
    }
    const std::vector<Key> rest = WithoutSpot(keys, spots);
    const int count = static_cast<int>(rest.size()), room = (std::max)(1, kMostRows + 1 - (bottom - top + 1));
    const int columns = !spots.Empty() ? (std::min)(kMostColumns, (std::max)(right - left + 1, (count + room - 1) / room)) : count > 6 ? 2 : 1;
    for (int i = 0; i < count; i++) {
        tiles.push_back(TileOf(game, keys, rest[i]));
        tiles.back().row = (spots.Empty() ? 0 : bottom - top + 1) + i / columns;
        tiles.back().column = i % columns;
    }
    return tiles;
}

inline std::vector<Tile> TilesToArrange(Game& game, const Hotkeys& keys, const Arrangement& spots, const Arranger& arranger) {
    std::vector<Tile> tiles;
    const int columns = spots.Columns(), count = (std::min)(arranger.Rows(spots) * columns, spots.Most());
    for (int i = 0; i < count; i++) {
        tiles.push_back(TileOf(game, keys, spots.At(i)));
        tiles.back().row = i / columns, tiles.back().column = i % columns, tiles.back().spot = i;
    }
    return tiles;
}

// ---------------------------------------------------------------- the picture. The game's menus are 1280 x 720 units
// on every screen, so sizes are the same share of the screen at any resolution.

struct Shape {
    double x = 0, y = 0, w = 0, h = 0;
    std::uint32_t fill = 0, line = 0;  // colours
    int fillAlpha = 0, lineAlpha = 0;  // percent
    std::string text;                  // a line of text instead of a box
    double size = 0;
    std::uint32_t color = 0;
    enum Align { Left, Center, Right } align = Left;
    bool wrap = false;  // up to the height; text that still doesn't fit is made smaller

    bool operator==(const Shape& o) const {
        return x == o.x && y == o.y && w == o.w && h == o.h && fill == o.fill && line == o.line && fillAlpha == o.fillAlpha &&
               lineAlpha == o.lineAlpha && text == o.text && size == o.size && color == o.color && align == o.align && wrap == o.wrap;
    }
};
using Part = std::vector<Shape>;  // redrawn as one, when something in it changed

struct Area { double x, y, w, h; int spot; };  // where a click means something

struct Picture {
    double x = 0, y = 0;  // its corner on the screen; everything below counts from there, before `scale`
    double scale = 1;     // under 1: all of it is drawn smaller, to fit the screen
    double w = 0, h = 0;
    std::vector<Part> parts;
    std::vector<Area> areas;
    bool Has(double atX, double atY) const {
        const double inX = (atX - x) / scale, inY = (atY - y) / scale;
        return !parts.empty() && inX >= 0 && inX < w && inY >= 0 && inY < h;
    }
    int SpotAt(double atX, double atY) const {
        const double inX = (atX - x) / scale, inY = (atY - y) / scale;
        for (const Area& a : areas)
            if (inX >= a.x && inX < a.x + a.w && inY >= a.y && inY < a.y + a.h) return a.spot;
        return -1;
    }
};

// What of the menu's area is visible. While playing, the game writes the name of a place you enter at the top right:
// from 356 units left of the edge, down to `names`.
struct Screen { double left = 0, top = 0, right = 1280, bottom = 720, names = 83; };

constexpr double kFromRight = 84;  // SkyUI's column of active effects has the corner itself
constexpr double kFromTop = 24;
constexpr double kUnderNames = 5;
constexpr double kFromBottom = 90;  // the stamina bar and the arrows are down there
constexpr double kGap = 3, kInset = 3;
constexpr std::uint32_t kGold = 0xE6C15C, kWhite = 0xF2F2F2, kGrey = 0xA8A8A8, kBlack = 0x000000;

inline Shape Box(double x, double y, double w, double h, std::uint32_t fill, int fillAlpha, std::uint32_t line, int lineAlpha) {
    Shape s;
    s.x = x, s.y = y, s.w = w, s.h = h, s.fill = fill, s.fillAlpha = fillAlpha, s.line = line, s.lineAlpha = lineAlpha;
    return s;
}
// A Flash text field keeps 2 units free on every side. Without the height for that, "make it fit" shrinks every text.
inline double TextHeight(double size, int lines = 1) { return lines * size * 1.2 + 4; }
inline Shape Text(double x, double y, double w, const std::string& text, double size, std::uint32_t color,
                  Shape::Align align = Shape::Left, int lines = 1) {
    Shape s;
    s.x = x, s.y = y, s.w = w, s.h = TextHeight(size, lines), s.text = text, s.size = size, s.color = color, s.align = align;
    s.wrap = lines > 1;
    return s;
}

// The more columns, the narrower: the window must stay right of the compass and of TrueHUD's boss bars.
inline double TileWidth(int columns) {
    const double widths[] = {0, 150, 112, 108, 82, 65, 54};
    return widths[columns];
}
inline int NameLines(int columns) { return columns >= 4 ? 2 : 1; }
inline double TileHeight(int columns) { return 11 + TextHeight(13, NameLines(columns)); }

inline Part DrawTile(const Tile& tile, int columns, double left, double top, bool marked) {
    const double w = TileWidth(columns), h = TileHeight(columns);
    const double x = left + tile.column * (w + kGap), y = top + tile.row * (h + kGap);
    const bool casting = tile.look == Tile::Casting, spell = tile.look >= Tile::Spell;
    Part part;
    part.push_back(Box(x, y, w, h, casting ? kGold : kBlack, casting ? 55 : spell ? 55 : 25,
                       marked || tile.look >= Tile::InHand ? kGold : kGrey, marked ? 100 : tile.look >= Tile::InHand ? 90 : spell ? 35 : 20));
    if (marked) part.push_back(Box(x + 2, y + 2, w - 4, h - 4, kGold, 20, kGold, 100));
    if (!tile.key) return part;
    const bool letters = columns >= 5;  // no room for words
    const std::string hand = !letters ? tile.hand : tile.hand == "both" ? "LR" : tile.hand == "left" ? "L" : tile.hand == "right" ? "R" : "";
    const double inner = w - 2 * kInset, handWidth = hand.empty() ? 0 : letters ? 16 : 28;
    part.push_back(Text(x + kInset, y - 0.5, inner - handWidth, KeyName(tile.key), 10, spell ? casting ? kWhite : kGold : kGrey));
    if (!hand.empty())
        part.push_back(Text(x + w - kInset - handWidth, y - 0.5, handWidth, hand, 10, casting ? kWhite : kGrey, Shape::Right));
    if (!tile.name.empty())
        part.push_back(Text(x + kInset, y + 10.5, inner, tile.name, 13, spell ? kWhite : kGrey, Shape::Left, NameLines(columns)));
    return part;
}

// At the top right. A window too tall for the screen gets smaller as a whole.
inline void PutTopRight(Picture& picture, const Screen& screen, double fromRight, double top) {
    picture.scale = (std::min)(1.0, (screen.bottom - kFromBottom - top) / picture.h);
    picture.x = screen.right - fromRight - picture.w * picture.scale, picture.y = top;
}

inline double GridWidth(int columns) { return columns * (TileWidth(columns) + kGap) - kGap; }

inline Picture DrawPlaying(const std::vector<Tile>& tiles, const Screen& screen) {
    Picture picture;
    if (tiles.empty()) return picture;
    int columns = 1, rows = 1;
    for (const Tile& tile : tiles) columns = (std::max)(columns, tile.column + 1), rows = (std::max)(rows, tile.row + 1);
    picture.w = GridWidth(columns), picture.h = rows * (TileHeight(columns) + kGap) - kGap;
    PutTopRight(picture, screen, kFromRight, (std::max)(screen.top + kFromTop, screen.names + kUnderNames));
    for (const Tile& tile : tiles) picture.parts.push_back(DrawTile(tile, columns, 0, 0, false));
    return picture;
}

// In the magic menu: the same window with a line under it that says how to arrange it.
inline Picture DrawInMenu(const std::vector<Tile>& tiles, const Screen& screen) {
    Picture picture = DrawPlaying(tiles, screen);
    const double w = (std::max)(picture.w, 150.0), top = picture.parts.empty() ? 0 : picture.h + kGap;
    for (Part& part : picture.parts)
        for (Shape& shape : part) shape.x += w - picture.w;
    picture.parts.push_back({Box(0, top, w, 18, kBlack, 55, kGrey, 35),
                             Text(2, top + 0.4, w - 4, "Home or click: arrange buttons", 11, kGold, Shape::Center)});
    picture.w = w, picture.h = top + 18;
    PutTopRight(picture, screen, kFromRight, screen.top + kFromTop);
    return picture;
}

inline Picture DrawArranging(const std::vector<Tile>& tiles, int columns, int marked, const std::vector<Key>& rest, const Screen& screen) {
    constexpr double pad = 12;
    Picture picture;
    int rows = 1;
    for (const Tile& tile : tiles) rows = (std::max)(rows, tile.row + 1);
    const double grid = GridWidth(columns), inner = (std::max)(grid, 330.0);
    picture.w = inner + 2 * pad;
    const double gridLeft = pad + (inner - grid) / 2, gridTop = pad + 40;
    double y = gridTop + rows * (TileHeight(columns) + kGap) + 5;
    Part words;
    words.push_back(Text(pad, pad - 4, inner, "Which button is where?", 16, kGold, Shape::Center));
    words.push_back(Text(pad, pad + 17, inner, "Press the mouse button that sits in the marked spot", 13, kWhite, Shape::Center));
    if (!rest.empty()) {
        std::string names;
        for (const Key key : rest) names += (names.empty() ? "" : ", ") + KeyName(key);
        words.push_back(Text(pad, y, inner, "No spot yet: " + names, 12, kGold, Shape::Center, 2));
        y += TextHeight(12, names.size() > 50 ? 2 : 1);
    }
    for (const std::string& line : {std::string("Arrows or click: choose a spot. Delete: empty it."),
                                    "Page Up / Page Down: columns (" + std::to_string(columns) + ")", std::string("Home: done")}) {
        words.push_back(Text(pad, y, inner, line, 12, kGrey, Shape::Center));
        y += 16;
    }
    picture.h = y + pad - 4;
    PutTopRight(picture, screen, kFromRight - pad, screen.top + kFromTop);
    picture.parts.push_back({Box(0, 0, picture.w, picture.h, kBlack, 85, kGold, 60)});
    picture.parts.push_back(words);
    for (const Tile& tile : tiles) {
        picture.parts.push_back(DrawTile(tile, columns, gridLeft, gridTop, tile.spot == marked));
        const Shape& box = picture.parts.back().front();
        picture.areas.push_back({box.x, box.y, box.w, box.h, tile.spot});
    }
    return picture;
}

}  // namespace hotkeys
