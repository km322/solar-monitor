#pragma once

#include <cstddef>

namespace solar {

/// The pictures of the scene, made for this project. Each letter is a dot in that Color, a space is see-through.

/// The sun without its rays.
constexpr char kSun[][13] = {
    "    ****",
    "  ********",
    " **********",
    " **********",
    "************",
    "************",
    "************",
    "************",
    " **********",
    " **********",
    "  ********",
    "    ****",
};

constexpr char kMoon[][11] = {
    "    ****",
    "  ****",
    " ****",
    " ***",
    "****",
    "****",
    "****",
    "*****    *",
    " *****  **",
    " *********",
    "  *******",
    "    ***",
};

constexpr char kCloud[][25] = {
    "         CCCCC",
    "       CCCCCCCCC  CCC",
    "   CCC CCCCCCCCCCCCCCC",
    "  CCCCCCCCCCCCCCCCCCCCC",
    " CCCCCCCCCCCCCCCCCCCCCCC",
    "CCCCCccCCCCCCcccCCCCCcCC",
    " cccccccccccccccccccccc",
};

constexpr char kPine[][12] = {
    "     l",
    "     l",
    "    llL",
    "    llL",
    "   lllLL",
    "    llL",
    "   lllLL",
    "  llllLLL",
    "   lllLL",
    "  llllLLL",
    " llllllLLL",
    "  llllLLL",
    " llllllLLL",
    "lllllllLLLL",
    " llllllLLL",
    "lllllllLLLL",
    "     K",
    "     K",
};

constexpr char kTree[][16] = {
    "     LLLL",
    "   LLLLLLLL",
    "  LLLLLLLLLl",
    " LLLLLLLLLLLl",
    " LLLLLLLLLLLll",
    "LLLLLLlLLLLLLl",
    "LLLLLLLLLLLLLll",
    "LLLLLLLLLLLLlll",
    "LLLlLLLLLlLLlll",
    " LLLLLLLLLLlll",
    " LLLLllLLlllll",
    "  lllllllllll",
    "    lllKlll",
    "      KK",
    "      KK",
    "      KK",
    "      KK",
    "     KKKK",
};

/// Two rows of panels on a stand.
constexpr char kPanels[][50] = {
    "        ppppppppppppppppppppppppppppppppppppppppp",
    "       pPPPsPPPpPPPsPPPpPPPsPPPpPPPsPPPpPPPsPPPp",
    "       pPPsPPPPpPPsPPPPpPPsPPPPpPPsPPPPpPPsPPPPp",
    "      pPsPPPPPpPsPPPPPpPsPPPPPpPsPPPPPpPsPPPPPp",
    "      pPPPPPPPpPPPPPPPpPPPPPPPpPPPPPPPpPPPPPPPp",
    "     pPPPPPPPpPPPPPPPpPPPPPPPpPPPPPPPpPPPPPPPp",
    "     pPPPPPPPpPPPPPPPpPPPPPPPpPPPPPPPpPPPPPPPp",
    "    pPPPPPPPpPPPPPPPpPPPPPPPpPPPPPPPpPPPPPPPp",
    "    ppppppppppppppppppppppppppppppppppppppppp",
    "   pPPPsPPPpPPPsPPPpPPPsPPPpPPPsPPPpPPPsPPPp",
    "   pPPsPPPPpPPsPPPPpPPsPPPPpPPsPPPPpPPsPPPPp",
    "  pPsPPPPPpPsPPPPPpPsPPPPPpPsPPPPPpPsPPPPPp",
    "  pPPPPPPPpPPPPPPPpPPPPPPPpPPPPPPPpPPPPPPPp",
    " pPPPPPPPpPPPPPPPpPPPPPPPpPPPPPPPpPPPPPPPp",
    " pPPPPPPPpPPPPPPPpPPPPPPPpPPPPPPPpPPPPPPPp",
    "pPPPPPPPpPPPPPPPpPPPPPPPpPPPPPPPpPPPPPPPp",
    "ppppppppppppppppppppppppppppppppppppppppp",
    "     SS             SS             SS",
    "     SS             SS             SS",
    "     SS             SS             SS",
    "     SS             SS             SS",
};

/// Covers the second panel of the lower row when it is drawn kBadPanelX and kBadPanelY from the corner of kPanels.
constexpr char kBadPanel[][11] = {
    "   !!!!!!!",
    "   !'!!!'!",
    "  !!'!'!!",
    "  !!!'!!!",
    " !!'!'!!",
    " !'!!!'!",
    "!!!!!!!",
};
constexpr int kBadPanelX = 9, kBadPanelY = 9;

/// Points at the bad panel.
constexpr char kMark[][10] = {
    " !!!!!!!",
    "!!!!''!!!",
    "!!!!''!!!",
    "!!!!''!!!",
    "!!!!''!!!",
    "!!!!!!!!!",
    "!!!!''!!!",
    " !!!!!!!",
    "   !!!",
    "    !",
};

constexpr char kHouse[][50] = {
    "                                   wwwwwwww",
    "                                   wwwwwwww",
    "             TTTT                   BBBBBB",
    "            TTTTTT                  BBBBBB",
    "           TTTWWTTTRRRRRRRRRRRRRRRRRRRRBBB",
    "          TTTWWWWTTTRRRRRRRRRRRRRRRRRRRBBB",
    "         TTTWWWWWWTTTRRRRRRRRRRRRRRRRRRRBB",
    "        TTTWWWWWWWWTTTrrrrrrrrrrrrrrrrrrrB",
    "       TTTWWWWWWWWWWTTTRRRRRRRRRRRRRRRRRRB",
    "      TTTWWTTTTTTTWWWTTTRRRRRRRRRRRRRRRRRR",
    "     TTTWWWT##T##TWWWWTTTRRRRRRRRRRRRRRRRRR",
    "    TTTWWWWT##T##TWWWWWTTTrrrrrrrrrrrrrrrrrr",
    "   TTTWWWWWTTTTTTTWWWWWWTTTRRRRRRRRRRRRRRRRR",
    "  TTTWWWWWWT##T##TWWWWWWWTTTRRRRRRRRRRRRRRRRR",
    " TTTWWWWWWWT##T##TWWWWWWWWTTTRRRRRRRRRRRRRRRRR",
    "TTTWWWWWWWWTTTTTTTWWWWWWWWWTTTrrrrrrrrrrrrrrrr",
    "TTWWWWWWWWWWWWWWWWWWWWWWWWWWTTTRRRRRRRRRRRRRRRR",
    "TWWWWWWWWWWWWWWWWWWWWWWWWWWWWTTRRRRRRRRRRRRRRRRR",
    "     WWWWWWWWWWWWWWWWWWWWWWTTTTTTTTTTTTTTTTTTTTTT",
    "     WWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWW",
    "     wwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwww",
    "     WWWTTTTTTTTTTTTTWWWWTTTTTTTTTWWTTTTTTTTTW",
    "     WWWT#####T#####TWWWWTBBBBBBBTWWT###T###TW",
    "     wwwT#####T#####TwwwwTBBBBBBBTwwT###T###Tw",
    "     WWWT#####T#####TWWWWTBBBBBBBTWWT###T###TW",
    "     WWWT#####T#####TWWWWTBBBBBBBTWWT###T###TW",
    "     wwwTTTTTTTTTTTTTwwwwTBBBBBBBTwwTTTTTTTTTw",
    "     WWWT#####T#####TWWWWTBBBBBBBTWWT###T###TW",
    "     WWWT#####T#####TWWWWTBBBBBBBTWWT###T###TW",
    "     wwwT#####T#####TwwwwTBBBBB*BTwwT###T###Tw",
    "     WWWTTTTTTTTTTTTTWWWWTBBBBBBBTWWTTTTTTTTTW",
    "     WWWWWWWWWWWWWWWWWWWWTBBBBBBBTWWWWWWWWWWWW",
    "     wwwwwwwwwwwwwwwwwwwwTBBBBBBBTwwwwwwwwwwww",
    "     WWWWWWWWWWWWWWWWWWWWTBBBBBBBTWWWWWWWWWWWW",
    "     WWWWWWWWWWWWWWWWWWWWTBBBBBBBTWWWWWWWWWWWW",
    "     wwwwwwwwwwwwwwwwwwwwTBBBBBBBTwwwwwwwwwwww",
};

/// With its wires, which go on to the right edge of the picture.
constexpr char kPylon[][27] = {
    "           S",
    "           S",
    "           S",
    "        SSS SSS",
    "     SSS  S S  SSS",
    "   SSSSSSSSSSSSSSSSS",
    "   T     S S S     T",
    "   T     S S S     T",
    "         SS SS     SSSS",
    "         SS SS         SSS",
    "       SSS   SSS",
    "  SSSSS  S   S  SSSSS",
    "SSSSSSSSSSSSSSSSSSSSSSS",
    "T       S S S S       T",
    "T       S  S  S       T",
    "        S  S  S       SSSS",
    "        S S S S",
    "        SS   SS",
    "     SSSSS   SSSSS",
    "   SSSSSSSSSSSSSSSSS",
    "   T    SS   SS    T",
    "   T   S  S S  S   T",
    "       S   S   S   SSSS",
    "       S  S S  S       SSS",
    "       S  S S  S",
    "       S S   S S",
    "       SS     SS",
    "       S       S",
    "      S         S",
    "      SS       SS",
    "      S S     S S",
    "      S  S   S  S",
    "      S   S S   S",
    "      S    S    S",
    "      S  S   S  S",
    "      S S     S S",
    "      SS       SS",
    "     SS         SS",
    "     S           S",
    "     SS         SS",
    "     S  S     S  S",
    "     S   S   S   S",
    "     S    S S    S",
    "     S     S     S",
    "    S    S   S    S",
    "    S   S     S   S",
    "    S  S       S  S",
    "    SS           SS",
    "    S             S",
};

template <size_t Rows, size_t Bytes>
constexpr int width_of(const char (&)[Rows][Bytes]) {
    return Bytes - 1;
}
template <size_t Rows, size_t Bytes>
constexpr int height_of(const char (&)[Rows][Bytes]) {
    return Rows;
}

}
