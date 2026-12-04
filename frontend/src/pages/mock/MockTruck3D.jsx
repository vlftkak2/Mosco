// MOCK: 트럭 적재 3D (three.js) — 차량 여러 대를 나란히, 코일 = 원통(고임목), 시트 = 판 묶음(받침목)
import { useEffect, useRef } from 'react';
import * as THREE from 'three';
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js';
import { CSS2DObject, CSS2DRenderer } from 'three/examples/jsm/renderers/CSS2DRenderer.js';
import classes from './MockIdeas.module.css';
import { fmt } from './mockTruckData';

const BED_Y = 1.15;      // 적재함 바닥 높이
const LANE = 5.2;        // 차 사이 간격

function ringTexture(color) {
  const size = 256;
  const canvas = document.createElement('canvas');
  canvas.width = size; canvas.height = size;
  const g = canvas.getContext('2d');
  g.fillStyle = color; g.fillRect(0, 0, size, size);
  g.strokeStyle = 'rgba(30, 41, 59, .14)';
  for (let r = size * 0.2; r < size * 0.5; r += 5) { g.beginPath(); g.arc(size / 2, size / 2, r, 0, Math.PI * 2); g.stroke(); }
  g.fillStyle = '#3b4656'; g.beginPath(); g.arc(size / 2, size / 2, size * 0.17, 0, Math.PI * 2); g.fill();
  const t = new THREE.CanvasTexture(canvas); t.colorSpace = THREE.SRGBColorSpace; return t;
}
function layerTexture(color) {
  const canvas = document.createElement('canvas');
  canvas.width = 8; canvas.height = 64;
  const g = canvas.getContext('2d');
  g.fillStyle = color; g.fillRect(0, 0, 8, 64);
  g.fillStyle = 'rgba(255,255,255,.6)';
  for (let y = 0; y < 64; y += 6.4) g.fillRect(0, y, 8, 1.2);
  const t = new THREE.CanvasTexture(canvas); t.colorSpace = THREE.SRGBColorSpace; return t;
}
const mat = (color, extra = {}) => new THREE.MeshStandardMaterial({ color, roughness: 0.55, metalness: 0.15, ...extra });
const label = (html, over) => {
  const el = document.createElement('div');
  el.className = `${classes.glLabel} ${over ? classes.glLabelOver : ''}`;
  el.innerHTML = html;
  return new CSS2DObject(el);
};
const box = (w, h, d, material) => new THREE.Mesh(new THREE.BoxGeometry(w, h, d), material);

function buildTruck(group, truck, t, z, drops) {
  const root = new THREE.Group();
  root.position.z = z;
  group.add(root);
  const W = truck.wid;
  // 적재함 · 차대
  const bed = box(truck.len, 0.12, W, mat('#d7dde5', { roughness: 0.8 }));
  bed.position.set(truck.len / 2, BED_Y - 0.06, 0); root.add(bed);
  const frame = box(truck.len + 1.4, 0.22, W * 0.55, mat('#334155'));
  frame.position.set(truck.len / 2 - 0.7, BED_Y - 0.25, 0); root.add(frame);
  // 옆판 (낮게)
  [-1, 1].forEach((s) => { const side = box(truck.len, 0.18, 0.05, mat('#b8c2cf')); side.position.set(truck.len / 2, BED_Y + 0.09, s * (W / 2 - 0.025)); root.add(side); });
  // 운전석
  const cab = box(1.9, 1.75, W, mat('#e5e9ef', { roughness: 0.4 }));
  cab.position.set(-1.25, BED_Y + 0.45, 0); root.add(cab);
  const stripe = box(1.92, 0.12, W + 0.01, mat('#e0434b'));
  stripe.position.set(-1.25, BED_Y + 0.1, 0); root.add(stripe);
  const glass = box(0.05, 0.7, W * 0.86, mat('#2b3a4f', { roughness: 0.15, metalness: 0.5 }));
  glass.position.set(-2.21, BED_Y + 0.85, 0); root.add(glass);
  [-1, 1].forEach((s) => { const sideGlass = box(0.9, 0.55, 0.02, mat('#2b3a4f', { roughness: 0.15, metalness: 0.5 })); sideGlass.position.set(-1.55, BED_Y + 0.9, s * (W / 2 + 0.005)); root.add(sideGlass); });
  const bumper = box(0.16, 0.3, W + 0.04, mat('#475569'));
  bumper.position.set(-2.24, BED_Y - 0.3, 0); root.add(bumper);
  [-1, 1].forEach((s) => { const lamp = box(0.04, 0.14, 0.34, mat('#fde68a', { emissive: '#fbbf24', emissiveIntensity: 0.4 })); lamp.position.set(-2.22, BED_Y - 0.05, s * (W / 2 - 0.3)); root.add(lamp); });
  // 바퀴
  const wheelGeo = new THREE.CylinderGeometry(0.48, 0.48, 0.36, 28);
  const wheelMat = mat('#1f2937', { roughness: 0.9 });
  const axles = truck.len > 8 ? [-1.2, truck.len - 2.2, truck.len - 1.0] : [-1.2, truck.len - 1.4];
  axles.forEach((x) => [-1, 1].forEach((s) => {
    const w = new THREE.Mesh(wheelGeo, wheelMat);
    w.rotation.x = Math.PI / 2; w.position.set(x, 0.48, s * (W / 2 - 0.12)); root.add(w);
  }));
  // 짐
  t.rows.forEach((row) => {
    let offset = -row.across / 2;
    row.items.forEach((u, i) => {
      if (u.kind === 'coil') {
        const r = u.dia / 2;
        const zc = offset + u.across / 2; offset += u.across + 0.25;
        const tex = ringTexture(u.color);
        const coil = new THREE.Mesh(new THREE.CylinderGeometry(r, r, u.width, 56),
          [mat(u.color, { roughness: 0.35, metalness: 0.35 }), new THREE.MeshStandardMaterial({ map: tex, roughness: 0.5 }), new THREE.MeshStandardMaterial({ map: tex, roughness: 0.5 })]);
        coil.rotation.x = Math.PI / 2;
        const y = BED_Y + r + 0.04;
        coil.position.set(row.x, y, zc);
        root.add(coil);
        drops.push({ obj: coil, y });
        // 고임목 (앞뒤)
        [-1, 1].forEach((s) => { const c = box(0.14, 0.16, u.width * 0.9, mat('#a16207', { roughness: 0.9 })); c.position.set(row.x + s * r * 0.72, BED_Y + 0.08, zc); root.add(c); });
      } else {
        const y = BED_Y + 0.1 + u.h / 2 + i * (u.h + 0.1);
        const side = new THREE.MeshStandardMaterial({ map: layerTexture(u.color), roughness: 0.4, metalness: 0.3 });
        const top = mat(u.color, { roughness: 0.3, metalness: 0.4 });
        const sheet = box(u.len, u.h, u.wid, [side, side, top, top, side, side]);
        sheet.position.set(row.x, y, 0);
        root.add(sheet);
        drops.push({ obj: sheet, y });
        [-0.35, 0.35].forEach((f) => { const b = box(0.1, 0.1, u.wid + 0.1, mat('#a16207', { roughness: 0.9 })); b.position.set(row.x + f * u.len, y - u.h / 2 - 0.05, 0); root.add(b); });
      }
    });
  });
  const pct = t.weight / truck.cap;
  const tag = label(`${t.no}호차 · ${truck.label}<em>${fmt(t.weight)} kg · 적재 ${Math.round(pct * 100)}%</em>`, pct > 1);
  tag.position.set(truck.len * 0.55, BED_Y + 2.9, 0); root.add(tag);
}

function dispose(obj) {
  obj.traverse((o) => {
    if (o.geometry) o.geometry.dispose();
    const ms = Array.isArray(o.material) ? o.material : o.material ? [o.material] : [];
    ms.forEach((m) => { m.map?.dispose(); m.dispose(); });
    if (o.isCSS2DObject) o.element.remove();
  });
  obj.removeFromParent();
}

export default function MockTruck3D({ result }) {
  const hostRef = useRef(null);
  const ctxRef = useRef(null);
  useEffect(() => {
    const host = hostRef.current;
    const width = host.clientWidth || 800;
    const height = host.clientHeight || 520;
    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(34, width / height, 0.1, 400);
    const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    renderer.setSize(width, height);
    renderer.outputColorSpace = THREE.SRGBColorSpace;
    renderer.shadowMap.enabled = false;
    host.appendChild(renderer.domElement);
    const labels = new CSS2DRenderer();
    labels.setSize(width, height);
    labels.domElement.className = classes.glLabels;
    host.appendChild(labels.domElement);
    scene.add(new THREE.HemisphereLight('#ffffff', '#94a3b8', 1.2));
    const sun = new THREE.DirectionalLight('#ffffff', 1.7); sun.position.set(6, 12, 8); scene.add(sun);
    const fill = new THREE.DirectionalLight('#dbeafe', 0.5); fill.position.set(-8, 4, -6); scene.add(fill);
    const floor = new THREE.Mesh(new THREE.CircleGeometry(60, 64), new THREE.MeshBasicMaterial({ color: '#0f172a', transparent: true, opacity: 0.04 }));
    floor.rotation.x = -Math.PI / 2; scene.add(floor);
    const controls = new OrbitControls(camera, renderer.domElement);
    controls.maxPolarAngle = Math.PI / 2.05;
    const render = () => { renderer.render(scene, camera); labels.render(scene, camera); };
    controls.addEventListener('change', render);
    const ctx = { scene, camera, controls, renderer, labels, render, group: null, anim: 0, host };
    ctxRef.current = ctx;
    const ro = new ResizeObserver(([e]) => {
      const w = Math.round(e.contentRect.width); const h = Math.round(e.contentRect.height);
      if (!w || !h) return;
      camera.aspect = w / h; camera.updateProjectionMatrix(); renderer.setSize(w, h); labels.setSize(w, h); render();
    });
    ro.observe(host);
    return () => {
      ro.disconnect(); cancelAnimationFrame(ctx.anim); controls.dispose();
      if (ctx.group) dispose(ctx.group);
      renderer.dispose(); renderer.forceContextLoss?.(); host.replaceChildren(); ctxRef.current = null;
    };
  }, []);

  useEffect(() => {
    const ctx = ctxRef.current;
    if (!ctx || !result) return;
    cancelAnimationFrame(ctx.anim);
    if (ctx.group) dispose(ctx.group);
    const group = new THREE.Group();
    ctx.scene.add(group);
    ctx.group = group;
    const drops = [];
    const n = result.trucks.length;
    result.trucks.forEach((t, i) => buildTruck(group, result.truck, t, (i - (n - 1) / 2) * LANE, drops));
    // 못 싣는 짐: 바닥에 빨간 테두리로
    result.cannot.forEach((u, i) => {
      const r = u.dia / 2;
      const coil = new THREE.Mesh(new THREE.CylinderGeometry(r, r, u.width, 48), new THREE.MeshStandardMaterial({ color: '#f3b4b7', transparent: true, opacity: 0.75 }));
      coil.rotation.x = Math.PI / 2;
      coil.position.set(result.truck.len + 2.6 + i * 1.8, r, ((n + 1) / 2) * LANE * 0.5);
      group.add(coil);
      const tag = label(`실을 수 없음<em>${u.name} · ${fmt(u.weight)} kg</em>`, true);
      tag.position.set(coil.position.x, r * 2 + 0.6, coil.position.z); group.add(tag);
    });
    group.position.x = -result.truck.len / 2 + 0.8;
    const span = Math.max(n * LANE, result.truck.len + 3);
    const { camera, controls } = ctx;
    camera.position.set(span * 0.55, span * 0.7, span * 1.25);
    controls.target.set(0, 1.2, 0);
    controls.minDistance = 4; controls.maxDistance = span * 3;
    controls.update();
    const reduce = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
    if (reduce) { ctx.render(); return; }
    drops.forEach((d) => { d.obj.position.y = d.y + 4; });
    const t0 = performance.now();
    const step = (now) => {
      let done = true;
      drops.forEach((d, i) => {
        const k = Math.min(1, Math.max(0, (now - t0 - i * 70) / 420));
        if (k < 1) done = false;
        const e = 1 - (1 - k) ** 3;
        d.obj.position.y = d.y + 4 * (1 - e);
      });
      ctx.render();
      if (!done) ctx.anim = requestAnimationFrame(step);
    };
    ctx.anim = requestAnimationFrame(step);
  }, [result]);

  return <div>
    <div ref={hostRef} className={classes.glHost} role="img" aria-label="트럭 적재 3D (마우스로 돌리기 · 휠로 확대)" />
    <div className={classes.glBar}><span>마우스 끌기 = 돌리기 · 휠 = 확대 · 오른쪽 끌기 = 옮기기</span><span>MOCK 데이터</span></div>
  </div>;
}
