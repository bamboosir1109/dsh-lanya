"""Check 2048 transitions independently of the game, from two observed boards."""
from life_state import need


def valid_board(cells):
    return (isinstance(cells, list) and len(cells) == 16 and
            all(type(n) is int and (n == 0 or 2 <= n <= 65536 and n & (n-1) == 0) for n in cells))


def choices(cells):
    """Each legal direction, with its deterministic board and gain *before* the random tile."""
    need(valid_board(cells), "board_unavailable")
    result = {}
    for direction in ("up", "down", "left", "right"):
        board, gain = [0]*16, 0
        for line in range(4):
            indices = [4*i+line if direction in ("up","down") else 4*line+i for i in range(4)]
            if direction in ("down","right"):
                indices.reverse()
            tiles = [cells[i] for i in indices if cells[i]]
            for i in indices:
                if not tiles:
                    break
                value = tiles.pop(0)
                if tiles and value == tiles[0]:
                    value += tiles.pop(0)
                    gain += value
                board[i] = value
        if board != cells:
            result[direction] = dict(board=board, gained=gain)
    return result


def previews(options):
    """Comparable, pre-spawn facts. Never rank moves or predict the random tile."""
    return {direction: dict(gain=move["gained"], empty=move["board"].count(0),
                            highest=max(move["board"]))
            for direction, move in options.items()}


def verify_move(old, direction, new):
    option = old["options"].get(direction)
    need(option and valid_board(new["board"]), "progress_unverified")
    changes = [(before, after) for before, after in zip(option["board"], new["board"]) if before != after]
    need(new["score"] == old["score"] + option["gained"] and new["moves"] == old["moves"] + 1 and
         changes in ([(0,2)], [(0,4)]), "progress_unverified")
    return dict(direction=direction, moves=new["moves"], score=new["score"], highest=max(new["board"]))
