import chess


def check_moves(puzzle, moves):
    solution = puzzle["solution"]
    board = chess.Board(puzzle["fen"])

    for move_number, uci in enumerate(moves):
        move = legal_move(board, uci)
        if move is None or move_number >= len(solution):
            return {"result": "wrong"}
        if uci != solution[move_number] and not is_checkmate_after(board, move):
            return {"result": "wrong"}
        board.push(move)

    if board.is_checkmate() or len(moves) == len(solution):
        return {"result": "solved"}
    return {"result": "correct", "reply": solution[len(moves)]}


def next_solution_move(puzzle, moves):
    solution = puzzle["solution"]
    on_track = moves == solution[:len(moves)]
    players_turn = len(moves) % 2 == 0
    if on_track and players_turn and len(moves) < len(solution):
        return solution[len(moves)]
    return None


def legal_move(board, uci):
    try:
        move = chess.Move.from_uci(uci)
    except ValueError:
        return None
    return move if move in board.legal_moves else None


def is_checkmate_after(board, move):
    board.push(move)
    checkmate = board.is_checkmate()
    board.pop()
    return checkmate
