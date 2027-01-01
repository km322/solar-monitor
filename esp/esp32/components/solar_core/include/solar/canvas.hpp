#pragma once

#include <cstddef>
#include <string_view>

namespace solar {

/// The letters that pictures are made of. A palette says how each one looks in the light of the moment.
enum class Color : char {
    kInk = '.',
    kEdge = '-',
    kMuted = ',',
    kWhite = '\'',
    kSolar = 'O',
    kHome = 'U',
    kGrid = 'E',
    kAlert = '!',
    kSun = '*',
    kSkyHigh = '1',
    kSkyMiddle = '2',
    kSkyLow = '3',
    kCloud = 'C',
    kCloudShade = 'c',
    kPeak = 'M',
    kSnow = 'm',
    kHill = 'H',
    kGrass = 'G',
    kGrassDark = 'g',
    kLeaf = 'L',
    kPine = 'l',
    kWood = 'K',
    kSand = 'A',
    kWall = 'W',
    kWallShade = 'w',
    kTrim = 'T',
    kRoof = 'R',
    kRoofDark = 'r',
    kBrick = 'B',
    kGlass = '#',
    kPanel = 'P',
    kPanelLine = 'p',
    kPanelShine = 's',
    kSteel = 'S'
};

/// A few rows of a picture, one letter for each dot. Drawing anywhere else does nothing, so the same calls make the
/// whole picture piece by piece in little memory.
class Canvas {
   public:
    /// `dots` has width * rows bytes.
    Canvas(char* dots, int width, int height, int top, int rows)
        : dots_(dots), width_(width), height_(height), top_(top), end_(top + rows) {}

    int width() const { return width_; }
    int height() const { return height_; }

    void dot(int x, int y, Color color) { fill(x, y, 1, 1, color); }
    void fill(int x, int y, int width, int height, Color color);
    /// `art` is one line of text for each row, made of Color letters. Spaces, and what a line lacks, are see-through.
    /// Only the first `rows` of it are drawn.
    template <size_t Rows, size_t Bytes>
    void picture(int x, int y, const char (&art)[Rows][Bytes], int rows = Rows) {
        picture(x, y, art[0], rows, Bytes);
    }
    /// Each dot of the letters is `scale` dots wide and high. Returns where the next letter would start.
    int text(int x, int y, std::string_view text, Color color, int scale = 1);

   private:
    void picture(int x, int y, const char* art, int rows, int bytes);

    char* dots_;
    int width_, height_, top_, end_;
};

/// The height of a letter.
inline constexpr int kLetterRows = 7;
/// The width of `text` without the space after its last letter.
int text_width(std::string_view text, int scale = 1);

}
