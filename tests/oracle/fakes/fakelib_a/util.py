class Length(int):
    pass


class Emu(Length):
    pass


class Pt(Length):
    def __new__(cls, points):
        return int.__new__(cls, points * 12700)
