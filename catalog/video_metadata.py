"""Read MP4 display dimensions without decoding or reading the media payload."""
import struct


def mp4_dimensions(video):
    was_closed = video.closed
    position = video.tell()
    try:
        video.seek(0, 2)
        length = video.tell()

        def boxes(start, end):
            while start + 8 <= end:
                video.seek(start)
                header = video.read(8)
                if len(header) != 8:
                    return
                size, kind = struct.unpack(">I4s", header)
                header_size = 8
                if size == 1:
                    extended = video.read(8)
                    if len(extended) != 8:
                        return
                    size = struct.unpack(">Q", extended)[0]
                    header_size = 16
                if size == 0:
                    size = end - start
                if size < header_size or start + size > end:
                    return
                yield kind, start + header_size, start + size
                start += size

        for kind, start, end in boxes(0, length):
            if kind != b"moov":
                continue
            for kind, track_start, track_end in boxes(start, end):
                if kind != b"trak":
                    continue
                for kind, header_start, header_end in boxes(track_start, track_end):
                    if kind != b"tkhd" or header_end - header_start < 84:
                        continue
                    video.seek(header_end - 44)
                    values = video.read(44)
                    matrix = struct.unpack(">9i", values[:36])
                    width, height = (round(value / 65536) for value in struct.unpack(">II", values[36:]))
                    if width <= 0 or height <= 0:
                        continue
                    if matrix[0] == matrix[4] == 0 and matrix[1] and matrix[3]:
                        width, height = height, width
                    return width, height
        return 0, 0
    finally:
        if was_closed:
            video.close()
        else:
            video.seek(position)
