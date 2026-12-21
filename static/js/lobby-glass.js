/* ============================================================================
   Chess Club IIITH — Interactive 3D Glass Board Engine
   - Dark mode: White crystal iridescent glass pieces on dark indigo board
   - Light mode: Black smoked obsidian glass pieces on frosted silver board
   - 5 mode pieces on carousel + permanent Pawn helper standing on board edge
   - Edge glass pawns for real pending challenges
   - 3 raised mini-boards when Bishop (Watch Live) is selected
   - Distinct move animations per piece + ripple search + opponent slide-in
   ============================================================================ */

(function () {
  'use strict';

  function createBackdropTexture(T, isDark) {
    const c = document.createElement('canvas');
    c.width = 512;
    c.height = 512;
    const ctx = c.getContext('2d');
    const grad = ctx.createRadialGradient(256, 220, 12, 256, 256, 390);
    if (isDark) {
      grad.addColorStop(0, '#5a2f43');
      grad.addColorStop(0.42, '#241445');
      grad.addColorStop(1, '#0c071e');
    } else {
      grad.addColorStop(0, '#fcfbff');
      grad.addColorStop(0.45, '#e2dcef');
      grad.addColorStop(1, '#c3b9da');
    }
    ctx.fillStyle = grad;
    ctx.fillRect(0, 0, 512, 512);
    const tex = new T.CanvasTexture(c);
    tex.encoding = T.sRGBEncoding;
    return tex;
  }

  function createMiniBoardTexture(T, isDark, seed, game) {
    const c = document.createElement('canvas');
    c.width = 256;
    c.height = 256;
    const ctx = c.getContext('2d');
    const sq = 32;
    const lightSq = isDark ? '#c6c0da' : '#f2eff8';
    const darkSq = isDark ? '#3a3058' : '#7a6fa0';
    for (let r = 0; r < 8; r++) {
      for (let f = 0; f < 8; f++) {
        ctx.fillStyle = (r + f) % 2 === 0 ? lightSq : darkSq;
        ctx.fillRect(f * sq, r * sq, sq, sq);
      }
    }
    if (game) {
      // Stylized pieces to evoke an active game in progress
      const pieces = [
        [0, 4, true], [7, 4, false], [3, 3, true], [4, 4, false],
        [2, 5, false], [5, 2, true], [1, 1, false], [6, 6, true],
        [3 + (seed % 2), 2, true], [4 - (seed % 2), 5, false],
        [1, 6, false], [6, 1, true],
      ];
      pieces.forEach(([r, f, isWhite]) => {
        const cx = f * sq + sq / 2;
        const cy = r * sq + sq / 2;
        ctx.beginPath();
        ctx.arc(cx, cy, sq * 0.28, 0, Math.PI * 2);
        ctx.fillStyle = isWhite ? '#ffffff' : '#18112b';
        ctx.fill();
        ctx.lineWidth = 2;
        ctx.strokeStyle = isWhite ? '#3a3058' : '#cfc9e2';
        ctx.stroke();
      });
      // Bottom caption strip with real pairing
      ctx.fillStyle = 'rgba(20, 12, 42, 0.82)';
      ctx.fillRect(0, 204, 256, 52);
      ctx.fillStyle = '#ffffff';
      ctx.font = 'bold 16px sans-serif';
      ctx.textAlign = 'center';
      const label = `${game.white_name || 'White'} vs ${game.black_name || 'Black'}`;
      ctx.fillText(label.length > 24 ? label.slice(0, 23) + '…' : label, 128, 228);
      ctx.fillStyle = '#ff9a76';
      ctx.font = '13px sans-serif';
      ctx.fillText(`LIVE · ${game.time_control || 'Lichess'}`, 128, 247);
    } else {
      // Graceful fallback when fewer than 3 club games are live
      ctx.fillStyle = isDark ? 'rgba(18, 11, 38, 0.72)' : 'rgba(255, 255, 255, 0.76)';
      ctx.fillRect(0, 0, 256, 256);
      ctx.fillStyle = isDark ? '#f7f4ff' : '#1b1030';
      ctx.font = 'bold 18px sans-serif';
      ctx.textAlign = 'center';
      ctx.fillText(seed === 1 ? 'Lichess TV' : 'Open slot', 128, 122);
      ctx.fillStyle = isDark ? '#c2b8da' : '#524869';
      ctx.font = '13px sans-serif';
      ctx.fillText(seed === 1 ? 'Click to watch top games' : 'No live club game', 128, 146);
    }
    const tex = new T.CanvasTexture(c);
    tex.encoding = T.sRGBEncoding;
    return tex;
  }

  function buildEnvironmentRT(T, renderer, isDark) {
    const envScene = new T.Scene();
    envScene.background = new T.Color(isDark ? '#1a1034' : '#3d3552');
    const lights = isDark
      ? [
          ['#ff6a2a', -6, 2.5, 2.5, 3.2],
          ['#38d9ff', 6.5, 3.2, 1.5, 3.0],
          ['#ffffff', 0, 9, 0.5, 2.8],
          ['#b967ff', 0, 1.5, -7, 2.6],
          ['#fff0dc', -3, 3.5, 7, 2.4],
        ]
      : [
          ['#ffffff', -5.5, 5, 4, 3.4],
          ['#a9dbff', 6, 3.5, 2.5, 2.8],
          ['#ffffff', 0, 9, 0, 3.2],
          ['#ffc8a8', -3.5, 2, -6, 2.4],
          ['#f4eeff', 2.5, 3, 7, 2.2],
        ];
    lights.forEach(([col, x, y, z, intensity]) => {
      const orb = new T.Mesh(
        new T.SphereGeometry(2.3, 14, 14),
        new T.MeshBasicMaterial({ color: new T.Color(col).multiplyScalar(intensity) })
      );
      orb.position.set(x, y, z);
      envScene.add(orb);
    });
    const pmrem = new T.PMREMGenerator(renderer);
    const rt = pmrem.fromScene(envScene, 0.035);
    pmrem.dispose();
    envScene.traverse(o => {
      if (o.isMesh) {
        o.geometry.dispose();
        o.material.dispose();
      }
    });
    return rt;
  }

  function makeGlassMaterial(T, isDark) {
    if (isDark) {
      // Dark mode -> White crystal iridescent glass pieces
      return new T.MeshPhysicalMaterial({
        color: '#f7f4ff',
        roughness: 0.05,
        metalness: 0.06,
        transmission: 0.86,
        thickness: 1.35,
        ior: 1.52,
        iridescence: 1.0,
        iridescenceIOR: 1.75,
        clearcoat: 1.0,
        clearcoatRoughness: 0.05,
        envMapIntensity: 1.9,
      });
    }
    // Light mode -> Deep glossy black smoked obsidian glass pieces
    return new T.MeshPhysicalMaterial({
      color: '#110c1c',
      roughness: 0.06,
      metalness: 0.36,
      transmission: 0.1,
      thickness: 1.8,
      ior: 1.62,
      iridescence: 0.85,
      iridescenceIOR: 1.7,
      clearcoat: 1.0,
      clearcoatRoughness: 0.03,
      envMapIntensity: 2.25,
    });
  }

  function makeOpponentMaterial(T, isDark) {
    // Contrasting opponent piece for the slide-in matchmaking scene
    if (isDark) {
      return new T.MeshPhysicalMaterial({
        color: '#1a1428',
        roughness: 0.09,
        metalness: 0.28,
        transmission: 0.36,
        thickness: 1.4,
        ior: 1.56,
        clearcoat: 1.0,
        envMapIntensity: 1.7,
        emissive: '#f2551f',
        emissiveIntensity: 0.14,
      });
    }
    return new T.MeshPhysicalMaterial({
      color: '#f4f0ff',
      roughness: 0.06,
      metalness: 0.08,
      transmission: 0.82,
      thickness: 1.3,
      ior: 1.52,
      clearcoat: 1.0,
      envMapIntensity: 1.8,
      emissive: '#d94814',
      emissiveIntensity: 0.12,
    });
  }

  function makeGhostMaterial(T, isDark) {
    return new T.MeshStandardMaterial({
      color: isDark ? '#8b79b6' : '#3d3452',
      metalness: isDark ? 0.78 : 0.5,
      roughness: isDark ? 0.28 : 0.32,
      transparent: true,
      opacity: isDark ? 0.42 : 0.28,
    });
  }

  function makeEdgePawnMaterial(T, isDark) {
    return new T.MeshPhysicalMaterial({
      color: isDark ? '#ffd4c4' : '#3a2b4d',
      roughness: 0.1,
      metalness: 0.14,
      transmission: isDark ? 0.72 : 0.35,
      thickness: 0.8,
      ior: 1.48,
      clearcoat: 1.0,
      envMapIntensity: 1.5,
      emissive: isDark ? '#f2551f' : '#d94814',
      emissiveIntensity: 0.2,
    });
  }

  function buildSculptedPieces(T, mat) {
    const base = [
      [0, 0], [0.84, 0], [0.86, 0.16], [0.76, 0.24],
      [0.64, 0.3], [0.7, 0.42], [0.58, 0.5], [0.44, 0.62],
    ];
    const lathe = (pts, segs = 48) => {
      const vecs = base.concat(pts).map(([x, y]) => new T.Vector2(x, y));
      return new T.Mesh(new T.LatheGeometry(vecs, segs), mat);
    };
    const sphere = (r, y, scaleY = 1) => {
      const m = new T.Mesh(new T.SphereGeometry(r, 28, 22), mat);
      m.position.y = y;
      m.scale.y = scaleY;
      return m;
    };

    function createKnight() {
      const parts = [lathe([[0.58, 0.72], [0.46, 0.86], [0, 0.88]])];

      // Sculpted neck & horse head profile
      const s = new T.Shape();
      s.moveTo(-0.4, 0);
      s.quadraticCurveTo(-0.56, 0.55, -0.34, 1.08);
      s.quadraticCurveTo(-0.18, 1.38, -0.58, 1.24); // jaw curve
      s.lineTo(-0.88, 1.44);                        // lower lip
      s.quadraticCurveTo(-0.96, 1.62, -0.78, 1.8);  // snout tip
      s.quadraticCurveTo(-0.42, 2.02, -0.1, 2.18);  // forehead
      s.lineTo(0.0, 2.58);                          // front ear tip
      s.lineTo(0.18, 2.28);                         // ear valley
      s.quadraticCurveTo(0.62, 2.05, 0.74, 1.48);   // arched crest
      s.quadraticCurveTo(0.8, 0.82, 0.44, 0);       // back of neck
      s.closePath();

      const head = new T.Mesh(
        new T.ExtrudeGeometry(s, {
          depth: 0.42,
          bevelEnabled: true,
          bevelThickness: 0.14,
          bevelSize: 0.09,
          bevelSegments: 5,
        }),
        mat
      );
      head.position.set(0.04, 0.72, -0.21);
      parts.push(head);

      // Second ear slightly offset for real 3D silhouette
      const ear = new T.Mesh(new T.ConeGeometry(0.12, 0.44, 12), mat);
      ear.position.set(0.14, 3.04, 0.14);
      ear.rotation.set(0.16, 0, -0.18);
      parts.push(ear);

      // Subtle mane ridge segments
      for (let i = 0; i < 4; i++) {
        const mane = new T.Mesh(new T.BoxGeometry(0.24, 0.18, 0.16), mat);
        mane.position.set(0.56 + (i === 1 ? 0.08 : 0), 2.56 - i * 0.34, 0);
        mane.rotation.z = -0.35 + i * 0.1;
        parts.push(mane);
      }
      return parts;
    }

    function createQueen() {
      const parts = [
        lathe([
          [0.36, 1.1], [0.28, 1.85], [0.56, 2.02], [0.34, 2.16],
          [0.44, 2.48], [0.64, 2.86], [0.46, 2.74], [0, 2.78],
        ]),
        sphere(0.19, 3.06),
      ];
      for (let i = 0; i < 6; i++) {
        const a = (i / 6) * Math.PI * 2;
        const tip = new T.Mesh(new T.SphereGeometry(0.085, 14, 12), mat);
        tip.position.set(Math.cos(a) * 0.56, 2.94, Math.sin(a) * 0.56);
        parts.push(tip);
      }
      return parts;
    }

    function createBishop() {
      const parts = [
        lathe([
          [0.34, 1.05], [0.26, 1.65], [0.52, 1.82], [0.28, 1.94],
          [0.46, 2.34], [0.34, 2.72], [0.16, 2.96], [0, 3.02],
        ]),
        sphere(0.14, 3.16),
      ];
      const band = new T.Mesh(new T.TorusGeometry(0.32, 0.055, 10, 28), mat);
      band.position.y = 2.54;
      band.rotation.x = 0.72;
      parts.push(band);
      return parts;
    }

    function createRook() {
      const parts = [
        lathe([
          [0.44, 1.05], [0.39, 1.72], [0.66, 1.9], [0.66, 2.28], [0, 2.28],
        ]),
      ];
      for (let i = 0; i < 4; i++) {
        const a = (i / 4) * Math.PI * 2 + Math.PI / 4;
        const merlon = new T.Mesh(new T.BoxGeometry(0.36, 0.34, 0.24), mat);
        merlon.position.set(Math.cos(a) * 0.52, 2.42, Math.sin(a) * 0.52);
        merlon.rotation.y = -a + Math.PI / 2;
        parts.push(merlon);
      }
      return parts;
    }

    function createKing() {
      const crossV = new T.Mesh(new T.BoxGeometry(0.16, 0.68, 0.18), mat);
      crossV.position.y = 3.36;
      const crossH = new T.Mesh(new T.BoxGeometry(0.56, 0.16, 0.18), mat);
      crossH.position.y = 3.42;
      return [
        lathe([
          [0.36, 1.15], [0.3, 2.02], [0.62, 2.2], [0.34, 2.34],
          [0.56, 2.86], [0.22, 3.04], [0, 3.08],
        ]),
        crossV,
        crossH,
      ];
    }

    function createPawn(scale = 1) {
      const pBase = [
        [0, 0], [0.68, 0], [0.7, 0.14], [0.54, 0.24],
        [0.44, 0.36], [0.3, 0.92], [0.46, 1.06], [0.28, 1.18], [0, 1.24],
      ].map(([x, y]) => new T.Vector2(x * scale, y * scale));
      const body = new T.Mesh(new T.LatheGeometry(pBase, 36), mat);
      const head = sphere(0.34 * scale, 1.54 * scale);
      return [body, head];
    }

    return {
      main: [createKnight, createQueen, createBishop, createRook, createKing, () => createPawn(1.0)],
      edgePawn: () => createPawn(0.46),
      opponent: createKnight,
    };
  }

  window.initGlassLobby = function initGlassLobby(config) {
    const T = window.THREE;
    const canvas = config.canvas;
    if (!T || !canvas) {
      if (config.onFallback) config.onFallback('Missing 3D renderer.');
      return null;
    }

    let renderer;
    try {
      renderer = new T.WebGLRenderer({ canvas, antialias: true, alpha: false });
    } catch (err) {
      if (config.onFallback) config.onFallback('WebGL unavailable.');
      return null;
    }

    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 1.5));
    renderer.outputEncoding = T.sRGBEncoding;
    renderer.toneMapping = T.ACESFilmicToneMapping;
    renderer.toneMappingExposure = 1.05;

    const scene = new T.Scene();
    const camera = new T.PerspectiveCamera(34, 1, 0.1, 100);
    const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)');

    let isDark = Boolean(config.isDark);
    let sel = 0; // 0=Knight,1=Queen,2=Bishop,3=Rook,4=King,5=Pawn
    let carouselSel = 0; // tracks 0..4 carousel rotation
    let cur = 0;
    let busy = false;
    let rippleStart = 0;
    let spin = 0;
    let mx = 0;
    let downX = null;
    let moveAnimStart = 0;
    let activeMoveKind = 'knight';
    let disposed = false;

    const moveKinds = ['knight', 'queen', 'bishop', 'rook', 'king', 'pawn'];
    let glassMat = makeGlassMaterial(T, isDark);
    let ghostMat = makeGhostMaterial(T, isDark);
    let edgePawnMat = makeEdgePawnMaterial(T, isDark);
    let opponentMat = makeOpponentMaterial(T, isDark);

    let envTarget = buildEnvironmentRT(T, renderer, isDark);
    scene.background = createBackdropTexture(T, isDark);
    scene.environment = envTarget.texture;

    const pieceBuilders = buildSculptedPieces(T, glassMat);
    const pieces = pieceBuilders.main.map((fn, i) => {
      const group = new T.Group();
      const parts = fn();
      group.add(...parts);
      const refl = group.clone();
      refl.traverse(obj => {
        if (obj.isMesh) obj.material = ghostMat;
      });
      refl.scale.y = -1;
      scene.add(group, refl);
      return { group, refl, index: i, isPawn: i === 5 };
    });

    // Opposing piece for accepted-challenge slide-in scene (#5)
    const oppBuilder = buildSculptedPieces(T, opponentMat);
    const opponentGroup = new T.Group();
    opponentGroup.add(...oppBuilder.opponent());
    opponentGroup.position.set(0, 0, -14);
    opponentGroup.rotation.y = Math.PI;
    opponentGroup.visible = false;
    scene.add(opponentGroup);
    let opponentActive = false;
    let opponentAnim = 0;

    // Board tiles
    const tiles = [];
    const tileGeom = new T.PlaneGeometry(1.6, 1.6);
    for (let i = -6; i <= 6; i++) {
      for (let k = -7; k <= 4; k++) {
        const isDarkSq = (i + k) & 1;
        const tMat = new T.MeshStandardMaterial({
          color: isDark
            ? (isDarkSq ? '#110b22' : '#7b739c')
            : (isDarkSq ? '#6e658a' : '#f4f2fa'),
          metalness: isDark ? 0.52 : 0.22,
          roughness: isDark ? 0.22 : 0.24,
          transparent: true,
          opacity: isDark ? 0.84 : 0.92,
        });
        tMat.userData.isDarkSq = Boolean(isDarkSq);
        const mesh = new T.Mesh(tileGeom, tMat);
        mesh.rotation.x = -Math.PI / 2;
        mesh.position.set(i * 1.6, 0, k * 1.6);
        tiles.push(mesh);
        scene.add(mesh);
      }
    }

    // 3 raised mini glass boards for Bishop (Watch Live) (#3)
    const liveBoards = [];
    for (let i = 0; i < 3; i++) {
      const group = new T.Group();
      const frame = new T.Mesh(
        new T.BoxGeometry(2.15, 2.15, 0.08),
        new T.MeshPhysicalMaterial({
          color: isDark ? '#d9d0f2' : '#3a3250',
          roughness: 0.15,
          metalness: 0.2,
          transparent: true,
          opacity: 0.55,
        })
      );
      const faceTex = createMiniBoardTexture(T, isDark, i + 1);
      const face = new T.Mesh(
        new T.PlaneGeometry(1.9, 1.9),
        new T.MeshBasicMaterial({ map: faceTex })
      );
      face.position.z = 0.05;
      group.add(frame, face);
      group.position.set((i - 1) * 2.8, -2.5, -2.6);
      group.rotation.y = (1 - i) * 0.18;
      group.visible = false;
      group.userData.liveIndex = i;
      liveBoards.push({ group, face, frame, data: null });
      scene.add(group);
    }

    // Edge glass pawns representing real open challenges (#2)
    const edgePawnGroup = new T.Group();
    scene.add(edgePawnGroup);
    let edgePawns = [];

    function disposeGroupGeometries(group) {
      group.traverse(o => {
        if (o.isMesh && o.geometry) o.geometry.dispose();
      });
    }

    function rebuildEdgePawns(challenges) {
      while (edgePawnGroup.children.length) {
        const child = edgePawnGroup.children[0];
        disposeGroupGeometries(child);
        edgePawnGroup.remove(child);
      }
      edgePawns = [];
      const list = (challenges || []).slice(0, 8);
      const spots = [
        [-6.6, -1.6], [6.6, -1.6],
        [-7.2, -4.0], [7.2, -4.0],
        [-5.2, -5.6], [5.2, -5.6],
        [-3.0, -6.2], [3.0, -6.2],
      ];
      const builder = buildSculptedPieces(T, edgePawnMat);
      list.forEach((ch, idx) => {
        const [px, pz] = spots[idx % spots.length];
        const pg = new T.Group();
        pg.add(...builder.edgePawn());
        pg.position.set(px, 0, pz);
        pg.userData.challenge = ch;
        edgePawnGroup.add(pg);
        edgePawns.push(pg);
      });
    }

    function refreshMiniBoardTextures() {
      liveBoards.forEach((lb, i) => {
        if (lb.face.material.map) lb.face.material.map.dispose();
        lb.face.material.map = createMiniBoardTexture(T, isDark, i + 1, lb.data);
        lb.face.material.needsUpdate = true;
        lb.frame.material.color.set(isDark ? '#d9d0f2' : '#3a3250');
      });
    }

    function applyTheme(dark) {
      isDark = Boolean(dark);
      if (scene.background && scene.background.dispose) scene.background.dispose();
      scene.background = createBackdropTexture(T, isDark);
      if (envTarget) envTarget.dispose();
      envTarget = buildEnvironmentRT(T, renderer, isDark);
      scene.environment = envTarget.texture;

      const newGlass = makeGlassMaterial(T, isDark);
      const newGhost = makeGhostMaterial(T, isDark);
      const newEdge = makeEdgePawnMaterial(T, isDark);
      const newOpp = makeOpponentMaterial(T, isDark);

      pieces.forEach(p => {
        p.group.traverse(o => { if (o.isMesh) o.material = newGlass; });
        p.refl.traverse(o => { if (o.isMesh) o.material = newGhost; });
      });
      opponentGroup.traverse(o => { if (o.isMesh) o.material = newOpp; });
      edgePawns.forEach(pg => pg.traverse(o => { if (o.isMesh) o.material = newEdge; }));

      glassMat.dispose();
      ghostMat.dispose();
      edgePawnMat.dispose();
      opponentMat.dispose();
      glassMat = newGlass;
      ghostMat = newGhost;
      edgePawnMat = newEdge;
      opponentMat = newOpp;

      tiles.forEach(m => {
        const dSq = m.material.userData.isDarkSq;
        m.material.color.set(
          isDark
            ? (dSq ? '#110b22' : '#7b739c')
            : (dSq ? '#6e658a' : '#f4f2fa')
        );
        m.material.metalness = isDark ? 0.52 : 0.22;
        m.material.roughness = isDark ? 0.22 : 0.24;
        m.material.opacity = isDark ? 0.84 : 0.92;
      });

      refreshMiniBoardTextures();
    }

    function setSize() {
      if (disposed) return;
      const w = canvas.clientWidth || window.innerWidth;
      const h = canvas.clientHeight || window.innerHeight;
      renderer.setSize(w, h, false);
      camera.aspect = w / h;
      camera.updateProjectionMatrix();
    }
    window.addEventListener('resize', setSize);
    setSize();

    const ray = new T.Raycaster();
    const pointer = new T.Vector2();

    function onPointerMove(e) {
      mx = e.clientX / Math.max(1, window.innerWidth) - 0.5;
      if (!config.onHoverChallenge && !config.onHoverLive) return;
      const rect = canvas.getBoundingClientRect();
      pointer.x = ((e.clientX - rect.left) / rect.width) * 2 - 1;
      pointer.y = -((e.clientY - rect.top) / rect.height) * 2 + 1;
      ray.setFromCamera(pointer, camera);

      if (edgePawns.length && config.onHoverChallenge) {
        const hits = ray.intersectObjects(edgePawns, true);
        if (hits.length) {
          let node = hits[0].object;
          while (node && !node.userData.challenge) node = node.parent;
          if (node) {
            config.onHoverChallenge(node.userData.challenge, e.clientX, e.clientY);
            canvas.style.cursor = 'pointer';
            return;
          }
        }
        config.onHoverChallenge(null, e.clientX, e.clientY);
      }

      const overMain = ray.intersectObjects(pieces.map(p => p.group), true).length > 0;
      const overLive = sel === 2 && ray.intersectObjects(liveBoards.map(b => b.group), true).length > 0;
      canvas.style.cursor = overMain || overLive ? 'pointer' : 'grab';
    }

    function onPointerDown(e) {
      downX = e.clientX;
    }

    function onPointerUp(e) {
      if (downX === null) return;
      const dx = e.clientX - downX;
      downX = null;
      if (Math.abs(dx) > 40) {
        const next = (carouselSel + (dx < 0 ? 1 : -1) + 5) % 5;
        selectMode(next);
        if (config.onSelectMode) config.onSelectMode(next);
        return;
      }
      const rect = canvas.getBoundingClientRect();
      pointer.x = ((e.clientX - rect.left) / rect.width) * 2 - 1;
      pointer.y = -((e.clientY - rect.top) / rect.height) * 2 + 1;
      ray.setFromCamera(pointer, camera);

      // Edge pawn click -> open challenges drawer
      if (edgePawns.length) {
        const eHits = ray.intersectObjects(edgePawns, true);
        if (eHits.length && config.onClickChallenge) {
          let node = eHits[0].object;
          while (node && !node.userData.challenge) node = node.parent;
          if (node) {
            config.onClickChallenge(node.userData.challenge);
            return;
          }
        }
      }

      // Live mini-board click when Bishop is active
      if (sel === 2) {
        const lHits = ray.intersectObjects(liveBoards.map(b => b.group), true);
        if (lHits.length && config.onClickLiveBoard) {
          let node = lHits[0].object;
          while (node && node.userData.liveIndex === undefined) node = node.parent;
          if (node !== null) {
            const board = liveBoards[node.userData.liveIndex];
            config.onClickLiveBoard(board ? board.data : null, node.userData.liveIndex);
            return;
          }
        }
      }

      // Main 6 pieces click
      const hits = ray.intersectObjects(pieces.map(p => p.group), true);
      if (hits.length) {
        let obj = hits[0].object;
        while (obj && obj.parent !== scene) obj = obj.parent;
        const idx = pieces.findIndex(p => p.group === obj);
        if (idx >= 0) {
          selectMode(idx);
          if (config.onSelectMode) config.onSelectMode(idx);
        }
      }
    }

    function onPointerLeave() {
      if (config.onHoverChallenge) config.onHoverChallenge(null, 0, 0);
      canvas.style.cursor = 'grab';
    }

    canvas.addEventListener('pointermove', onPointerMove);
    canvas.addEventListener('pointerdown', onPointerDown);
    canvas.addEventListener('pointerup', onPointerUp);
    canvas.addEventListener('pointerleave', onPointerLeave);

    function selectMode(idx) {
      sel = ((idx % 6) + 6) % 6;
      if (sel < 5) carouselSel = sel;
      activeMoveKind = moveKinds[sel];
      moveAnimStart = performance.now();
      spin = 0;
    }

    function setSearching(active) {
      busy = Boolean(active);
      if (busy) rippleStart = performance.now();
    }

    function getMoveOffset(kind, elapsedMs, calm) {
      if (calm) return { x: 0, y: 0, z: 0, tiltX: 0, tiltZ: 0 };
      const t = Math.min(1, elapsedMs / 560);
      const easeOut = 1 - Math.pow(1 - t, 3);
      const bell = Math.sin(t * Math.PI);
      if (kind === 'knight') {
        // Knight's L-hop arc
        return { x: Math.sin(t * Math.PI) * 0.65, y: bell * 1.45, z: bell * 0.55, tiltX: -bell * 0.22, tiltZ: -bell * 0.14 };
      }
      if (kind === 'bishop') {
        // Bishop diagonal glide
        return { x: (1 - easeOut) * -1.4, y: bell * 0.35, z: (1 - easeOut) * -1.1, tiltX: 0, tiltZ: bell * 0.08 };
      }
      if (kind === 'rook') {
        // Rook crisp straight slide
        return { x: (1 - easeOut) * 1.6, y: 0, z: 0, tiltX: 0, tiltZ: 0 };
      }
      if (kind === 'queen') {
        // Queen sweeping curve
        return { x: Math.sin((1 - easeOut) * Math.PI) * 0.9, y: bell * 0.5, z: (1 - easeOut) * -0.9, tiltX: -bell * 0.08, tiltZ: 0 };
      }
      if (kind === 'king') {
        // King dignified single step
        return { x: 0, y: bell * 0.28, z: (1 - easeOut) * -0.6, tiltX: 0, tiltZ: 0 };
      }
      // Pawn quick forward march
      return { x: 0, y: bell * 0.38, z: bell * 0.55, tiltX: -bell * 0.14, tiltZ: 0 };
    }

    function loop(now) {
      if (disposed) return;
      const calm = reducedMotion.matches;
      const d = ((carouselSel - cur) % 5 + 7.5) % 5 - 2.5;
      cur += calm ? d : d * 0.09;

      const far = Math.max(1, 1.18 / Math.max(0.5, camera.aspect));
      camera.position.set(calm ? 0 : mx * 1.45, 4.15 * far, 12.6 * far);
      camera.lookAt(0, 1.15, -0.4);

      const moveElapsed = now - moveAnimStart;

      pieces.forEach((p, i) => {
        if (p.isPawn) {
          // Permanent Pawn helper stands prominently on the right-front edge
          const isMe = sel === 5;
          const off = isMe ? getMoveOffset('pawn', moveElapsed, calm) : { x: 0, y: 0, z: 0, tiltX: 0, tiltZ: 0 };
          const px = 4.65 + off.x;
          const pz = 2.05 + off.z;
          const py = off.y + (isMe && !calm ? 0.18 + Math.sin(now / 360) * 0.06 : 0);
          p.group.position.set(px, py, pz);
          p.refl.position.set(px, -py, pz);
          p.group.rotation.set(off.tiltX, isMe && !calm ? Math.sin(now / 700) * 0.35 : -0.35, off.tiltZ);
          p.refl.rotation.copy(p.group.rotation);
          if (config.onTagPosition) {
            const v = new T.Vector3(px, 2.35, pz).project(camera);
            config.onTagPosition(
              i,
              ((v.x + 1) / 2) * canvas.clientWidth,
              ((1 - v.y) / 2) * canvas.clientHeight,
              false
            );
          }
          return;
        }

        const n = (((i - cur) % 5) + 7.5) % 5 - 2.5;
        const q = n * Math.PI * 0.4;
        const isMe = i === sel;
        const off = isMe ? getMoveOffset(activeMoveKind, moveElapsed, calm) : { x: 0, y: 0, z: 0, tiltX: 0, tiltZ: 0 };
        const baseHop = isMe && !calm && busy ? 0.42 + Math.sin(now / 210) * 0.14 : 0;
        const px = Math.sin(q) * 5.0 + off.x;
        const pz = Math.cos(q) * 3.4 - 3.3 + off.z;
        const py = off.y + baseHop;

        p.group.position.set(px, py, pz);
        p.refl.position.set(px, -py, pz);

        if (isMe && !calm) spin += busy ? 0.045 : 0.0045;
        const ry = isMe ? Math.sin(spin) * (busy ? Math.PI : 0.52) : 0;
        p.group.rotation.set(off.tiltX, ry, off.tiltZ);
        p.refl.rotation.set(off.tiltX, ry, off.tiltZ);

        if (config.onTagPosition) {
          const v = new T.Vector3(px, 3.7, pz).project(camera);
          config.onTagPosition(
            i,
            ((v.x + 1) / 2) * canvas.clientWidth,
            ((1 - v.y) / 2) * canvas.clientHeight,
            isMe || pz < -4.2 || canvas.clientWidth < 640
          );
        }
      });

      // Raised mini-boards for Bishop (Watch Live) (#3)
      const showLive = sel === 2;
      liveBoards.forEach((lb, i) => {
        const targetY = showLive ? 2.85 + Math.sin(now / 900 + i) * 0.08 : -2.6;
        if (showLive) lb.group.visible = true;
        lb.group.position.y += calm ? (targetY - lb.group.position.y) : (targetY - lb.group.position.y) * 0.1;
        if (!showLive && lb.group.position.y < -1.8) lb.group.visible = false;
      });

      // Opposing piece slide-in scene (#5)
      if (opponentActive) {
        opponentGroup.visible = true;
        opponentAnim = Math.min(1, opponentAnim + (calm ? 1 : 0.045));
        const ease = 1 - Math.pow(1 - opponentAnim, 3);
        opponentGroup.position.set(0, Math.sin(ease * Math.PI) * 0.6, -12 + ease * 8.4);
      } else {
        opponentGroup.visible = false;
      }

      // Board ripple when searching (#4/mood protection)
      const rippleColor = isDark ? '#f2551f' : '#d94814';
      tiles.forEach(m => {
        const dist = Math.hypot(m.position.x, m.position.z);
        m.material.emissive.set(rippleColor);
        if ((busy || opponentActive) && !calm) {
          const wave = Math.max(0, Math.sin(dist * 1.35 - (now - rippleStart) / 185));
          m.material.emissiveIntensity = wave * (busy ? 0.5 : 0.28);
        } else {
          m.material.emissiveIntensity = 0;
        }
      });

      renderer.render(scene, camera);
    }

    renderer.setAnimationLoop(loop);

    return {
      selectMode,
      setTheme: applyTheme,
      setSearching,
      updateChallenges: rebuildEdgePawns,
      updateLiveMatches: function (liveMatches) {
        const list = liveMatches || [];
        liveBoards.forEach((lb, i) => {
          lb.data = list[i] || null;
        });
        refreshMiniBoardTextures();
      },
      showOpponentScene: function () {
        opponentActive = true;
        opponentAnim = 0;
        rippleStart = performance.now();
      },
      clearOpponentScene: function () {
        opponentActive = false;
      },
      dispose: function () {
        disposed = true;
        renderer.setAnimationLoop(null);
        window.removeEventListener('resize', setSize);
        canvas.removeEventListener('pointermove', onPointerMove);
        canvas.removeEventListener('pointerdown', onPointerDown);
        canvas.removeEventListener('pointerup', onPointerUp);
        canvas.removeEventListener('pointerleave', onPointerLeave);
        while (edgePawnGroup.children.length) {
          const child = edgePawnGroup.children[0];
          disposeGroupGeometries(child);
          edgePawnGroup.remove(child);
        }
        liveBoards.forEach(lb => {
          if (lb.face.material.map) lb.face.material.map.dispose();
        });
        if (scene.background && scene.background.dispose) scene.background.dispose();
        if (envTarget) envTarget.dispose();
        glassMat.dispose();
        ghostMat.dispose();
        edgePawnMat.dispose();
        opponentMat.dispose();
        renderer.dispose();
      },
    };
  };
})();
