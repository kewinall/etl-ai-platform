"""Bounded prefix preview; all rows must still be validated by the parser."""
MAX_PREVIEW_BYTES=1024*1024


class Preview(list):
    def __init__(self):
        super().__init__()
        self.bytes=0
        self.full=False

    def append(self,row):
        if len({key.strip().casefold() for key in row}) != len(row):
            raise ValueError('duplicate row keys after stripping whitespace and case folding')
        size=2+sum(16+6*len(key.encode())+(6*len(value.encode()) if isinstance(value,str) else 8)
                   for key,value in row.items())
        if self.full or self.bytes+size>MAX_PREVIEW_BYTES:
            self.full=True
            return
        self.bytes+=size
        super().append(row)
