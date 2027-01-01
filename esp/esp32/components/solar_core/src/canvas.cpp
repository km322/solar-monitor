#include "solar/canvas.hpp"

#include <algorithm>
#include <cstdint>

namespace solar {
namespace {

constexpr int kLetterColumns = 5;
constexpr int kSpaceColumns = 3;
/// What has a letter below, kPerLine in each of its lines. Anything else is a space.
constexpr std::string_view kLetters = "0123456789.:-!ABCDEFGHIJKLMNOPQRSTUVWXYZkh";
constexpr int kPerLine = 14;
constexpr char kLetterPictures[][kPerLine * (kLetterColumns + 1)] = {
    " ##    #     ##    ##     #   ####   ##   ####   ##    ##                     #",
    "#  #  ##    #  #  #  #   ##   #     #  #     #  #  #  #  #                    #",
    "#  #   #       #     #  # #   #     #       #   #  #  #  #        #           #",
    "#  #   #      #    ##   # #   ###   ###     #    ##    ###              ###   #",
    "#  #   #     #       #  ####     #  #  #   #    #  #     #                    #",
    "#  #   #    #     #  #    #   #  #  #  #   #    #  #  #  #        #",
    " ##   ###   ####   ##     #    ##    ##    #     ##    ##   #                 #",
    "",
    " ###  ####   ###  ####  ####  ####   ###  #   # ###      #  #   # #     #   # #   #",
    "#   # #   # #   # #   # #     #     #   # #   #  #       #  #  #  #     ## ## ##  #",
    "#   # #   # #     #   # #     #     #     #   #  #       #  # #   #     # # # # # #",
    "##### ####  #     #   # ###   ###   # ### #####  #       #  ##    #     #   # #  ##",
    "#   # #   # #     #   # #     #     #   # #   #  #    #  #  # #   #     #   # #   #",
    "#   # #   # #   # #   # #     #     #   # #   #  #    #  #  #  #  #     #   # #   #",
    "#   # ####   ###  ####  ####  #      ###  #   # ###    ##   #   # ####  #   # #   #",
    "",
    " ###  ####   ###  ####   ###  ##### #   # #   # #   # #   # #   # ##### #     #",
    "#   # #   # #   # #   # #   #   #   #   # #   # #   # #   # #   #     # #     #",
    "#   # #   # #   # #   # #       #   #   # #   # #   #  # #  #   #    #  #  #  #",
    "#   # ####  #   # ####   ###    #   #   # #   # #   #   #    # #    #   # #   ###",
    "#   # #     # # # # #       #   #   #   # #   # # # #  # #    #    #    ##    #  #",
    "#   # #     #  #  #  #  #   #   #   #   #  # #  ## ## #   #   #   #     # #   #  #",
    " ###  #      ## # #   #  ###    #    ###    #   #   # #   #   #   ##### #  #  #  #",
};

/// The same with a byte for each column, which has the top dot in its lowest bit.
struct Font {
    uint8_t columns[kLetters.size() + 1][kLetterColumns] = {};

    constexpr Font() {
        for (size_t letter = 0; letter < kLetters.size(); ++letter) {
            const auto* const lines = kLetterPictures + letter / kPerLine * (kLetterRows + 1);
            const size_t left = letter % kPerLine * (kLetterColumns + 1);
            for (int column = 0; column < kLetterColumns; ++column) {
                for (int row = 0; row < kLetterRows; ++row) {
                    if (lines[row][left + column] == '#') columns[letter][column] |= 1 << row;
                }
            }
        }
    }
};
constexpr Font kFont;

/// Its columns; kLetterColumns of them.
const uint8_t* find_letter(char code) { return kFont.columns[std::min(kLetters.find(code), kLetters.size())]; }

int columns_of(const uint8_t* letter) {
    int count = kLetterColumns;
    while (count > 0 && !letter[count - 1]) --count;
    return count ? count : kSpaceColumns;
}

}

void Canvas::fill(int x, int y, int width, int height, Color color) {
    const int left = std::max(x, 0), right = std::min(x + width, width_);
    if (left >= right) return;
    for (int row = std::max(y, top_); row < std::min(y + height, end_); ++row) {
        std::fill_n(dots_ + (row - top_) * width_ + left, right - left, static_cast<char>(color));
    }
}

void Canvas::picture(int x, int y, const char* art, int rows, int bytes) {
    for (int row = std::max(0, top_ - y); row < std::min(rows, end_ - y); ++row) {
        const char* const line = art + row * bytes;
        for (int column = 0; line[column]; ++column) {
            if (line[column] != ' ') dot(x + column, y + row, static_cast<Color>(line[column]));
        }
    }
}

int Canvas::text(int x, int y, std::string_view text, Color color, int scale) {
    for (char code : text) {
        const uint8_t* const letter = find_letter(code);
        const int columns = columns_of(letter);
        for (int column = 0; column < columns; ++column, x += scale) {
            for (int row = 0; row < kLetterRows; ++row) {
                if (letter[column] >> row & 1) fill(x, y + row * scale, scale, scale, color);
            }
        }
        x += scale;
    }
    return x;
}

int text_width(std::string_view text, int scale) {
    int columns = -1;
    for (char code : text) columns += columns_of(find_letter(code)) + 1;
    return columns * scale;
}

}
