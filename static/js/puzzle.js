const PIECE_NAMES = { p: 'pawn', n: 'knight', b: 'bishop', r: 'rook', q: 'queen', k: 'king' };
const DRAWING_COLORS = { green: '#15781B', red: '#882020', blue: '#003088', gold: '#E8A317' };

const pause = (milliseconds) => new Promise((resolve) => setTimeout(resolve, milliseconds));

class PuzzleBoard {
  constructor(puzzle) {
    this.puzzle = puzzle;
    this.puzzleStartPly = puzzle.game_moves.length;
    this.startFen = this.puzzleStartPly > 0 ? undefined : puzzle.fen;

    this.board = document.getElementById('puzzle-board');
    this.squaresElement = document.getElementById('puzzle-squares');
    this.drawingsElement = document.getElementById('puzzle-drawings');
    this.statusElement = document.getElementById('puzzle-status');
    this.popupElement = document.getElementById('move-popup');
    this.promotionPicker = document.getElementById('promotion-picker');
    this.moveListElement = document.getElementById('move-list');
    this.scoreNoteElement = document.getElementById('score-note');
    this.topPlayerBar = document.getElementById('top-player');
    this.bottomPlayerBar = document.getElementById('bottom-player');
    this.urls = {
      check: this.board.dataset.checkUrl,
      hint: this.board.dataset.hintUrl,
      solution: this.board.dataset.solutionUrl,
    };
    this.csrfToken = document.querySelector('[name=csrfmiddlewaretoken]').value;

    this.listenForInput();
    this.startPuzzle();
  }

  startPuzzle() {
    this.game = new Chess(this.startFen);
    this.puzzle.game_moves.forEach((uci) => this.playUci(uci));
    this.playerColor = this.game.turn();
    this.orientation = this.playerColor;
    this.selectedSquare = null;
    this.drawings = [];
    this.moveMark = null;
    this.busy = false;
    this.finished = false;
    this.popupElement.hidden = true;
    this.showStatus(`You play ${this.colorName(this.playerColor)}. Find the best move.`, 'info');
    this.showLatest();
  }

  listenForInput() {
    this.board.addEventListener('contextmenu', (event) => event.preventDefault());
    this.board.addEventListener('pointerdown', (event) => this.pointerDown(event));
    this.board.addEventListener('pointerup', (event) => this.pointerUp(event));
    document.addEventListener('keydown', (event) => this.pressKey(event));

    const buttonActions = {
      'flip-board': () => this.flipBoard(),
      'retry-puzzle': () => { if (!this.busy) this.startPuzzle(); },
      'show-hint': () => this.showHint(),
      'show-solution': () => this.showSolution(),
      'first-move': () => this.goToPly(0),
      'previous-move': () => this.goToPly(this.viewPly - 1),
      'next-move': () => this.goToPly(this.viewPly + 1),
      'last-move': () => this.showLatest(),
    };
    Object.entries(buttonActions).forEach(([id, action]) => {
      document.getElementById(id).addEventListener('click', action);
    });
  }

  pressKey(event) {
    const keyActions = {
      ArrowLeft: () => this.goToPly(this.viewPly - 1),
      ArrowRight: () => this.goToPly(this.viewPly + 1),
      ArrowUp: () => this.goToPly(0),
      ArrowDown: () => this.showLatest(),
    };
    const action = keyActions[event.key];
    if (!action) return;
    event.preventDefault();
    action();
  }

  pointerDown(event) {
    if (event.target.closest('#promotion-picker')) return;
    const square = this.squareUnderPointer(event);
    if (!square) return;

    if (event.button === 0) {
      this.clickSquare(square);
    }
    if (event.button === 2) {
      this.board.setPointerCapture(event.pointerId);
      this.drawingStart = { square, color: this.drawingColor(event) };
    }
  }

  pointerUp(event) {
    if (event.button !== 2 || !this.drawingStart) return;
    const square = this.squareUnderPointer(event);
    if (square) this.toggleDrawing(this.drawingStart.square, square, this.drawingStart.color);
    this.drawingStart = null;
  }

  squareUnderPointer(event) {
    const rect = this.board.getBoundingClientRect();
    const column = Math.floor(((event.clientX - rect.left) / rect.width) * 8);
    const row = Math.floor(((event.clientY - rect.top) / rect.height) * 8);
    const outsideBoard = column < 0 || column > 7 || row < 0 || row > 7;
    return outsideBoard ? null : this.squaresInViewOrder()[row * 8 + column];
  }

  clickSquare(square) {
    this.drawings = [];
    if (!this.isShowingLatest()) {
      this.showLatest();
      return;
    }
    if (!this.isPlayersTurn()) {
      this.render();
      return;
    }

    if (this.legalTargetsOf(this.selectedSquare).includes(square)) {
      this.playPlayerMove(this.selectedSquare, square);
      return;
    }

    const piece = this.game.get(square);
    const clickedOwnPiece = piece && piece.color === this.playerColor;
    this.selectedSquare = clickedOwnPiece && square !== this.selectedSquare ? square : null;
    this.render();
  }

  isPlayersTurn() {
    return !this.finished && !this.busy && this.game.turn() === this.playerColor;
  }

  async playPlayerMove(from, to) {
    this.busy = true;
    this.selectedSquare = null;
    const promotion = this.isPromotion(from, to) ? await this.choosePromotion() : undefined;
    this.game.move({ from, to, promotion });
    this.moveMark = null;
    this.showLatest();
    this.checkWithServer(to);
  }

  isPromotion(from, to) {
    return this.game.moves({ square: from, verbose: true }).some((move) => move.to === to && move.promotion);
  }

  choosePromotion() {
    this.promotionPicker.hidden = false;
    return new Promise((resolve) => {
      this.promotionPicker.onclick = (event) => {
        const button = event.target.closest('button');
        if (!button) return;
        this.promotionPicker.hidden = true;
        resolve(button.dataset.piece);
      };
    });
  }

  async checkWithServer(landingSquare) {
    let answer;
    try {
      answer = await this.askServer(this.urls.check);
    } catch (error) {
      this.game.undo();
      this.busy = false;
      this.showLatest();
      this.showStatus('Could not reach the server. Please try that move again.', 'error');
      return;
    }

    if (answer.result === 'wrong') {
      this.markMove(landingSquare, 'wrong');
      this.showPopup('Wrong move', 'wrong');
      this.showStatus('That is not the move. Try again.', 'error');
      await pause(900);
      this.takeBackWrongMove();
    } else if (answer.result === 'solved') {
      this.markMove(landingSquare, 'right');
      this.showPopup('Solved!', 'right');
      this.finish('Solved! Well played.', 'success');
      this.showScoreNote(answer.score_message);
    } else {
      this.markMove(landingSquare, 'right');
      this.showPopup('Correct!', 'right');
      this.showStatus('Correct! Keep going.', 'success');
      await pause(600);
      this.playOpponentMove(answer.reply);
    }
  }

  takeBackWrongMove() {
    this.game.undo();
    this.moveMark = null;
    this.busy = false;
    this.showLatest();
  }

  playOpponentMove(uci) {
    this.playUci(uci);
    this.busy = false;
    this.showStatus('Your turn. Find the next move.', 'info');
    this.showLatest();
  }

  async showHint() {
    if (!this.isPlayersTurn()) return;
    try {
      const answer = await this.askServer(this.urls.hint);
      this.drawings = [{ from: answer.hint.slice(0, 2), to: answer.hint.slice(2, 4), color: 'gold' }];
      this.showLatest();
    } catch (error) {
      this.showStatus('Could not load a hint right now.', 'error');
    }
  }

  async showSolution() {
    if (this.busy || this.finished) return;
    this.busy = true;

    let answer;
    try {
      answer = await this.askServer(this.urls.solution);
    } catch (error) {
      this.busy = false;
      this.showStatus('Could not load the solution right now.', 'error');
      return;
    }

    this.drawings = [];
    this.selectedSquare = null;
    this.showScoreNote(answer.score_message);
    this.showStatus('Playing the solution...', 'info');
    const remainingMoves = answer.solution.slice(this.puzzleMoves().length);
    for (const uci of remainingMoves) {
      await pause(600);
      this.playUci(uci);
      this.showLatest();
    }
    this.finish('That was the solution.', 'info');
  }

  finish(message, kind) {
    this.finished = true;
    this.busy = false;
    this.showStatus(message, kind);
  }

  async askServer(url) {
    const response = await fetch(url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-CSRFToken': this.csrfToken },
      body: JSON.stringify({ puzzle_id: this.puzzle.id, moves: this.puzzleMoves() }),
    });
    if (!response.ok) throw new Error(`Server answered ${response.status}`);
    return response.json();
  }

  playUci(uci) {
    this.game.move({ from: uci.slice(0, 2), to: uci.slice(2, 4), promotion: uci[4] });
  }

  puzzleMoves() {
    return this.game.history({ verbose: true })
      .slice(this.puzzleStartPly)
      .map((move) => move.from + move.to + (move.promotion || ''));
  }

  totalPlies() {
    return this.game.history().length;
  }

  isShowingLatest() {
    return this.viewPly === this.totalPlies();
  }

  showLatest() {
    this.goToPly(this.totalPlies());
  }

  goToPly(ply) {
    this.viewPly = Math.max(0, Math.min(ply, this.totalPlies()));
    this.selectedSquare = null;
    this.render();
  }

  shownPosition() {
    if (this.isShowingLatest()) return this.game;
    const position = new Chess(this.startFen);
    this.game.history({ verbose: true }).slice(0, this.viewPly).forEach((move) => position.move(move));
    return position;
  }

  markMove(square, kind) {
    this.moveMark = { ply: this.totalPlies(), square, kind };
    this.render();
  }

  flipBoard() {
    this.orientation = this.orientation === 'w' ? 'b' : 'w';
    this.render();
  }

  render() {
    const position = this.shownPosition();
    const legalTargets = this.legalTargetsOf(this.selectedSquare);
    const lastMove = this.lastMoveSquares(position);
    const kingInCheck = position.in_check() ? this.kingSquare(position, position.turn()) : null;
    const markedSquare = this.moveMark && this.moveMark.ply === this.viewPly ? this.moveMark.square : null;

    this.squaresElement.innerHTML = '';
    this.squaresInViewOrder().forEach((square, index) => {
      const piece = position.get(square);
      const cell = document.createElement('div');
      cell.className = `puzzle-square ${this.isDarkSquare(square) ? 'dark' : 'light'}`;

      if (lastMove.includes(square)) cell.classList.add('last-move');
      if (square === this.selectedSquare) cell.classList.add('selected');
      if (square === kingInCheck) cell.classList.add('in-check');
      if (square === markedSquare) cell.classList.add(`marked-${this.moveMark.kind}`);
      if (legalTargets.includes(square)) cell.classList.add(piece ? 'capture-target' : 'move-target');

      if (piece) {
        const pieceElement = document.createElement('div');
        pieceElement.className = `puzzle-piece ${piece.color === 'w' ? 'white' : 'black'} ${PIECE_NAMES[piece.type]}`;
        cell.append(pieceElement);
      }

      const isLeftColumn = index % 8 === 0;
      const isBottomRow = index >= 56;
      if (isLeftColumn) cell.append(this.coordinateLabel('rank', square[1]));
      if (isBottomRow) cell.append(this.coordinateLabel('file', square[0]));

      this.squaresElement.append(cell);
    });

    this.renderDrawings();
    this.renderMoveList();
    this.renderPlayerBars(position);
  }

  renderPlayerBars(position) {
    const topColor = this.orientation === 'w' ? 'b' : 'w';
    this.renderPlayerBar(this.topPlayerBar, topColor, position);
    this.renderPlayerBar(this.bottomPlayerBar, this.orientation, position);
  }

  renderPlayerBar(bar, color, position) {
    const player = this.puzzle.players[color];
    const isYou = color === this.playerColor;
    const isTheirTurn = position.turn() === color;

    bar.classList.toggle('to-move', isTheirTurn);
    bar.querySelector('.turn-box').hidden = !isTheirTurn;
    bar.querySelector('.player-avatar').className = `player-avatar ${color === 'w' ? 'white' : 'black'}`;
    bar.querySelector('.player-avatar').textContent = player.name.slice(0, 2).toUpperCase();
    bar.querySelector('.player-name').textContent = player.name;
    bar.querySelector('.player-detail').textContent =
      `${player.rating || '?'} · ${this.colorName(color)}${isYou ? ' · You' : ''}`;
  }

  renderMoveList() {
    const blackMovesFirst = new Chess(this.startFen).turn() === 'b';
    this.moveListElement.innerHTML = '';

    let row = null;
    this.game.history().forEach((san, index) => {
      const ply = index + 1;
      const plyCountedFromWhite = blackMovesFirst ? index + 1 : index;
      const isWhiteMove = plyCountedFromWhite % 2 === 0;

      if (isWhiteMove || index === 0) {
        row = this.newMoveRow(Math.floor(plyCountedFromWhite / 2) + 1);
        if (!isWhiteMove) row.append(document.createElement('span'));
      }
      row.append(this.moveButton(san, ply));
    });

    const currentMove = this.moveListElement.querySelector('.current');
    if (!currentMove) {
      this.moveListElement.scrollTop = 0;
      return;
    }
    const currentRow = currentMove.parentElement;
    currentRow.classList.add('current-row');
    this.moveListElement.scrollTop = currentRow.offsetTop - this.moveListElement.clientHeight / 2;
  }

  newMoveRow(moveNumber) {
    const row = document.createElement('div');
    row.className = 'move-row';
    const number = document.createElement('span');
    number.className = 'move-number';
    number.textContent = `${moveNumber}.`;
    row.append(number);
    this.moveListElement.append(row);
    return row;
  }

  moveButton(san, ply) {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'move';
    button.textContent = san;
    if (ply > this.puzzleStartPly) button.classList.add('puzzle-move');
    if (ply === this.viewPly) button.classList.add('current');
    button.addEventListener('click', () => this.goToPly(ply));
    return button;
  }

  coordinateLabel(kind, text) {
    const label = document.createElement('span');
    label.className = `coordinate ${kind}`;
    label.textContent = text;
    return label;
  }

  squaresInViewOrder() {
    const files = this.orientation === 'w' ? 'abcdefgh' : 'hgfedcba';
    const ranks = this.orientation === 'w' ? '87654321' : '12345678';
    const squares = [];
    for (const rank of ranks) {
      for (const file of files) squares.push(file + rank);
    }
    return squares;
  }

  isDarkSquare(square) {
    const fileNumber = 'abcdefgh'.indexOf(square[0]);
    const rankNumber = Number(square[1]);
    return (fileNumber + rankNumber) % 2 === 1;
  }

  legalTargetsOf(square) {
    if (!square) return [];
    return this.game.moves({ square, verbose: true }).map((move) => move.to);
  }

  lastMoveSquares(position) {
    const history = position.history({ verbose: true });
    if (history.length > 0) {
      const lastMove = history[history.length - 1];
      return [lastMove.from, lastMove.to];
    }
    const onlyHavePuzzlePosition = this.puzzleStartPly === 0;
    if (onlyHavePuzzlePosition) {
      return [this.puzzle.last_move.slice(0, 2), this.puzzle.last_move.slice(2, 4)];
    }
    return [];
  }

  kingSquare(position, color) {
    return this.squaresInViewOrder().find((square) => {
      const piece = position.get(square);
      return piece && piece.type === 'k' && piece.color === color;
    });
  }

  drawingColor(event) {
    if (event.shiftKey) return 'red';
    if (event.altKey) return 'blue';
    return 'green';
  }

  toggleDrawing(from, to, color) {
    const existing = this.drawings.find((drawing) => drawing.from === from && drawing.to === to);
    this.drawings = this.drawings.filter((drawing) => drawing !== existing);
    if (!existing || existing.color !== color) this.drawings.push({ from, to, color });
    this.renderDrawings();
  }

  renderDrawings() {
    const arrowheads = Object.entries(DRAWING_COLORS).map(([name, color]) => `
      <marker id="arrowhead-${name}" orient="auto" markerWidth="4" markerHeight="4" refX="2.05" refY="2">
        <path d="M0,0 V4 L3,2 Z" fill="${color}"></path>
      </marker>`).join('');
    const shapes = this.drawings.map((drawing) => (
      drawing.from === drawing.to ? this.squareShape(drawing) : this.arrowShape(drawing)
    )).join('');
    this.drawingsElement.innerHTML = `<defs>${arrowheads}</defs>${shapes}`;
  }

  squareShape({ from, color }) {
    const center = this.squareCenter(from);
    return `<rect x="${center.x - 0.44}" y="${center.y - 0.44}" width="0.88" height="0.88" fill="none"
      stroke="${DRAWING_COLORS[color]}" stroke-width="0.07"></rect>`;
  }

  arrowShape({ from, to, color }) {
    const start = this.squareCenter(from);
    const end = this.squareCenter(to);
    const length = Math.hypot(end.x - start.x, end.y - start.y);
    const roomForArrowhead = 0.3 / length;
    const stopX = end.x - (end.x - start.x) * roomForArrowhead;
    const stopY = end.y - (end.y - start.y) * roomForArrowhead;
    return `<line x1="${start.x}" y1="${start.y}" x2="${stopX}" y2="${stopY}"
      stroke="${DRAWING_COLORS[color]}" stroke-width="0.16" stroke-linecap="butt"
      marker-end="url(#arrowhead-${color})"></line>`;
  }

  squareCenter(square) {
    const index = this.squaresInViewOrder().indexOf(square);
    return { x: (index % 8) + 0.5, y: Math.floor(index / 8) + 0.5 };
  }

  showPopup(text, kind) {
    this.popupElement.textContent = text;
    this.popupElement.className = `move-popup ${kind}`;
    this.popupElement.hidden = false;
    clearTimeout(this.popupTimer);
    this.popupTimer = setTimeout(() => { this.popupElement.hidden = true; }, 1400);
  }

  showScoreNote(text) {
    if (text) this.scoreNoteElement.textContent = text;
  }

  showStatus(text, kind) {
    this.statusElement.textContent = text;
    this.statusElement.className = `puzzle-status ${kind}`;
  }

  colorName(color) {
    return color === 'w' ? 'White' : 'Black';
  }
}

document.addEventListener('DOMContentLoaded', () => {
  const puzzle = JSON.parse(document.getElementById('puzzle-data').textContent);
  new PuzzleBoard(puzzle);
});
