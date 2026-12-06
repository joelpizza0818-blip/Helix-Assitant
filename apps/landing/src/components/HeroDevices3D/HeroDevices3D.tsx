import { useEffect, useRef, useState } from 'react';
import * as THREE from 'three';
import { RoomEnvironment } from 'three/examples/jsm/environments/RoomEnvironment.js';
import { loadModel } from '../three/loadModel';
import { markHeroSettled } from '../three/sceneSchedule';
import './HeroDevices3D.css';

const LAPTOP_URL = new URL('../../Multimedia/helix-laptop-space-black.glb', import.meta.url).href;
const PHONE_URL = new URL('../../Multimedia/helix-telefono-space-black.glb', import.meta.url).href;
/* Sharper capture for the laptop screen than the one baked into the model (cropped to the screen's 1.87:1). */
const LAPTOP_SCREEN_URL = new URL('../../Multimedia/hero-laptop-screen.webp', import.meta.url).href;

/*
 * Resting pose of each device: the laptop sits to the right, turned so it
 * faces the visitor's left; the phone stands in front of it on the left,
 * turned a little further and leaning back. A device stays wherever the
 * visitor leaves it.
 */
const LAPTOP_HOME = { x: 0.55, z: -0.25, yaw: -0.36 };
const PHONE_HOME = { x: -1.45, z: 1.25, yaw: -0.82, roll: 0.07, scale: 1.15 };

const CAMERA = { fov: 19, elevation: THREE.MathUtils.degToRad(27), distance: 14.2, target: new THREE.Vector3(-0.05, 1.12, 0.35) };

const YAW_PER_PX = 0.0085;
const PITCH_PER_PX = 0.005;
const MAX_PITCH = 0.42;
const INERTIA_DAMPING = 5.5; // 1/s
const MAX_FLING = 9; // rad/s, so a flick adds well under half a turn
const KEY_STEP = 0.4;

type Spin = {
  group: THREE.Group;
  yaw: number;
  pitch: number;
  velocity: number;
};

type HeroDevices3DProps = {
  label: string;
  onUnavailable: () => void;
};

const easeOutExpo = (t: number) => (t >= 1 ? 1 : 1 - 2 ** (-10 * t));

function wrapAngle(angle: number) {
  return Math.atan2(Math.sin(angle), Math.cos(angle));
}

function hasWebGL() {
  try {
    const canvas = document.createElement('canvas');
    return Boolean(canvas.getContext('webgl2') ?? canvas.getContext('webgl'));
  } catch {
    return false;
  }
}

/** Wraps a model so it rotates around its own centre while resting on the floor. */
function mountOnPivot(model: THREE.Object3D) {
  const box = new THREE.Box3().setFromObject(model);
  const centre = box.getCenter(new THREE.Vector3());
  const holder = new THREE.Group();
  const spin = new THREE.Group();
  spin.position.set(centre.x, centre.y - box.min.y, centre.z);
  model.position.set(-centre.x, -box.min.y - (centre.y - box.min.y), -centre.z);
  spin.add(model);
  holder.add(spin);
  return { holder, spin };
}

export function HeroDevices3D({ label, onUnavailable }: HeroDevices3DProps) {
  const mountRef = useRef<HTMLDivElement>(null);
  const [ready, setReady] = useState(false);
  const [interacted, setInteracted] = useState(false);
  const onUnavailableRef = useRef(onUnavailable);
  onUnavailableRef.current = onUnavailable;

  useEffect(() => {
    const mount = mountRef.current;
    if (!mount) return;
    if (!hasWebGL()) {
      markHeroSettled();
      onUnavailableRef.current();
      return;
    }

    const reduceMotion = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches ?? false;
    let disposed = false;

    let renderer: THREE.WebGLRenderer;
    try {
      renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true, powerPreference: 'high-performance' });
    } catch {
      markHeroSettled();
      onUnavailableRef.current();
      return;
    }
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    renderer.setClearColor(0x000000, 0);
    renderer.outputColorSpace = THREE.SRGBColorSpace;
    renderer.toneMapping = THREE.NeutralToneMapping;
    renderer.toneMappingExposure = 1.05;
    renderer.shadowMap.enabled = true;
    renderer.shadowMap.type = THREE.PCFShadowMap;
    const canvas = renderer.domElement;
    canvas.className = 'hero-devices-3d__canvas';
    canvas.tabIndex = 0;
    canvas.setAttribute('aria-label', label);
    canvas.setAttribute('role', 'img');
    mount.appendChild(canvas);

    const scene = new THREE.Scene();
    const pmrem = new THREE.PMREMGenerator(renderer);
    const room = new RoomEnvironment();
    const envTarget = pmrem.fromScene(room, 0.04);
    scene.environment = envTarget.texture;
    scene.environmentIntensity = 0.5;

    const camera = new THREE.PerspectiveCamera(CAMERA.fov, 1, 0.1, 100);
    camera.position.set(
      CAMERA.target.x,
      CAMERA.target.y + Math.sin(CAMERA.elevation) * CAMERA.distance,
      CAMERA.target.z + Math.cos(CAMERA.elevation) * CAMERA.distance,
    );
    camera.lookAt(CAMERA.target);

    // Soft white key from the front-left, warm accent rim from behind on the right.
    const key = new THREE.DirectionalLight(0xffffff, 1.6);
    key.position.set(-4, 9, 6);
    key.castShadow = true;
    key.shadow.mapSize.set(1024, 1024);
    key.shadow.camera.left = -5;
    key.shadow.camera.right = 5;
    key.shadow.camera.top = 5;
    key.shadow.camera.bottom = -5;
    key.shadow.radius = 6;
    key.shadow.bias = -0.0005;
    scene.add(key);

    const rim = new THREE.DirectionalLight(0xff9f1c, 1.1);
    rim.position.set(7, 2, -7);
    scene.add(rim);

    const floor = new THREE.Mesh(new THREE.PlaneGeometry(30, 30), new THREE.ShadowMaterial({ opacity: 0.6 }));
    // What this scene creates, and so frees on unmount; the models themselves are shared.
    const owned: { dispose: () => void }[] = [floor.geometry, floor.material];
    floor.rotation.x = -Math.PI / 2;
    floor.receiveShadow = true;
    scene.add(floor);

    const stage = new THREE.Group();
    scene.add(stage);

    const stageSpin: Spin = { group: stage, yaw: 0, pitch: 0, velocity: 0 };
    let laptopSpin: Spin | null = null;
    let phoneSpin: Spin | null = null;
    let hinge: THREE.Object3D | null = null;
    let hingeOpen = 0;

    // ── Render on demand ─────────────────────────────────────────────
    let frame = 0;
    let lastTime = 0;
    let visible = true;
    let entranceStart = -1;
    let dragging: Spin | null = null;
    let lastPointerX = 0;
    let lastPointerY = 0;
    let lastMoveTime = 0;

    let spinList: Spin[] = [stageSpin];

    const applySpin = (spin: Spin) => {
      spin.group.rotation.y = spin.yaw;
      spin.group.rotation.x = spin.pitch;
    };

    const step = (now: number) => {
      frame = 0;
      const dt = lastTime === 0 ? 1 / 60 : Math.min(0.05, (now - lastTime) / 1000);
      lastTime = now;
      let active = false;

      // Entrance: the lid opens and both devices settle onto the surface.
      if (entranceStart >= 0) {
        const t = Math.min(1, (now - entranceStart) / 1600);
        const tPhone = Math.min(1, Math.max(0, (now - entranceStart - 160) / 1400));
        if (hinge) hinge.rotation.x = THREE.MathUtils.lerp(1.15, hingeOpen, easeOutExpo(t));
        if (laptopSpin) laptopSpin.group.parent!.position.y = THREE.MathUtils.lerp(-0.25, 0, easeOutExpo(t));
        if (phoneSpin) phoneSpin.group.parent!.position.y = THREE.MathUtils.lerp(-0.45, 0, easeOutExpo(tPhone));
        if (t >= 1 && tPhone >= 1) {
          entranceStart = -1;
          markHeroSettled(); // scenes further down may build now
        }
        else active = true;
      }

      for (const spin of spinList) {
        if (spin !== dragging) {
          // After release, a flick coasts to a stop and the device stays there.
          if (Math.abs(spin.velocity) > 0.0005) {
            spin.yaw += spin.velocity * dt;
            spin.velocity *= Math.exp(-INERTIA_DAMPING * dt);
            active = true;
          } else if (spin.velocity !== 0) {
            spin.velocity = 0;
            spin.yaw = wrapAngle(spin.yaw);
          }
        }
        applySpin(spin);
      }

      if (dragging) active = true;
      renderer.render(scene, camera);
      if (active && visible) frame = requestAnimationFrame(step);
      else lastTime = 0;
    };

    const requestRender = () => {
      if (frame === 0 && !disposed) frame = requestAnimationFrame(step);
    };

    // ── Size ─────────────────────────────────────────────────────────
    const resize = () => {
      const { width, height } = mount.getBoundingClientRect();
      if (width === 0 || height === 0) return;
      renderer.setSize(width, height, false);
      camera.aspect = width / height;
      camera.updateProjectionMatrix();
      requestRender();
    };
    const resizeObserver = new ResizeObserver(resize);
    resizeObserver.observe(mount);
    resize();

    const intersection = new IntersectionObserver(([entry]) => {
      visible = entry.isIntersecting;
      if (visible) requestRender();
    });
    intersection.observe(mount);

    // ── Interaction ──────────────────────────────────────────────────
    const raycaster = new THREE.Raycaster();
    const pointer = new THREE.Vector2();

    const pickSpin = (event: PointerEvent): Spin => {
      const rect = canvas.getBoundingClientRect();
      pointer.set(((event.clientX - rect.left) / rect.width) * 2 - 1, -((event.clientY - rect.top) / rect.height) * 2 + 1);
      raycaster.setFromCamera(pointer, camera);
      const candidates = [laptopSpin, phoneSpin].filter((s): s is Spin => s !== null);
      const hit = raycaster.intersectObjects(candidates.map((s) => s.group), true)[0];
      if (!hit) return stageSpin;
      return candidates.find((s) => {
        let node: THREE.Object3D | null = hit.object;
        while (node) {
          if (node === s.group) return true;
          node = node.parent;
        }
        return false;
      }) ?? stageSpin;
    };

    const onPointerDown = (event: PointerEvent) => {
      if (event.button !== 0 || !laptopSpin) return;
      dragging = pickSpin(event);
      dragging.velocity = 0;
      lastPointerX = event.clientX;
      lastPointerY = event.clientY;
      lastMoveTime = performance.now();
      canvas.setPointerCapture(event.pointerId);
      canvas.classList.add('is-dragging');
      setInteracted(true);
      requestRender();
    };

    const onPointerMove = (event: PointerEvent) => {
      if (!dragging) return;
      const now = performance.now();
      const dx = event.clientX - lastPointerX;
      const dy = event.clientY - lastPointerY;
      lastPointerX = event.clientX;
      lastPointerY = event.clientY;
      const deltaYaw = dx * YAW_PER_PX;
      dragging.yaw += deltaYaw;
      // On touch, vertical movement scrolls the page instead of tilting.
      if (event.pointerType !== 'touch') {
        const limit = dragging === stageSpin ? MAX_PITCH * 0.5 : MAX_PITCH;
        dragging.pitch = THREE.MathUtils.clamp(dragging.pitch + dy * PITCH_PER_PX, -limit, limit);
      }
      const dt = Math.max(16, now - lastMoveTime) / 1000;
      const sample = THREE.MathUtils.clamp(deltaYaw / dt, -MAX_FLING, MAX_FLING);
      dragging.velocity = THREE.MathUtils.lerp(dragging.velocity, sample, 0.6);
      lastMoveTime = now;
      requestRender();
    };

    const endDrag = (event: PointerEvent) => {
      if (!dragging) return;
      // A pause before letting go means no fling.
      if (performance.now() - lastMoveTime > 80) dragging.velocity = 0;
      dragging = null;
      if (canvas.hasPointerCapture(event.pointerId)) canvas.releasePointerCapture(event.pointerId);
      canvas.classList.remove('is-dragging');
      requestRender();
    };

    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return;
      event.preventDefault();
      stageSpin.yaw += event.key === 'ArrowLeft' ? -KEY_STEP : KEY_STEP;
      setInteracted(true);
      requestRender();
    };

    canvas.addEventListener('pointerdown', onPointerDown);
    canvas.addEventListener('pointermove', onPointerMove);
    canvas.addEventListener('pointerup', endDrag);
    canvas.addEventListener('pointercancel', endDrag);
    canvas.addEventListener('keydown', onKeyDown);

    // ── Load ─────────────────────────────────────────────────────────
    const textureLoader = new THREE.TextureLoader();
    const maxAnisotropy = renderer.capabilities.getMaxAnisotropy();

    const prepare = (root: THREE.Object3D) => {
      root.traverse((node) => {
        const mesh = node as THREE.Mesh;
        if (!mesh.isMesh) return;
        mesh.castShadow = true;
        const materials = Array.isArray(mesh.material) ? mesh.material : [mesh.material];
        for (const material of materials) {
          const textured = material as THREE.MeshStandardMaterial;
          if (textured.map) textured.map.anisotropy = maxAnisotropy;
          // Screens are unlit: keep the captures' real colours.
          if ((material as THREE.MeshBasicMaterial).isMeshBasicMaterial) material.toneMapped = false;
        }
      });
    };

    const findScreen = (root: THREE.Object3D) => {
      let screen: THREE.Mesh | null = null;
      root.traverse((node) => {
        const mesh = node as THREE.Mesh;
        const material = mesh.isMesh ? (mesh.material as THREE.MeshBasicMaterial) : null;
        if (material?.isMeshBasicMaterial && material.map && material.transparent === false) screen = mesh;
      });
      return screen as THREE.Mesh | null;
    };

    Promise.all([
      loadModel(LAPTOP_URL),
      loadModel(PHONE_URL),
      textureLoader.loadAsync(LAPTOP_SCREEN_URL).catch(() => null),
    ])
      .then(async ([laptop, phone, laptopScreen]) => {
        if (laptopScreen) owned.push(laptopScreen);
        if (disposed) return;
        prepare(laptop);
        prepare(phone);

        const screen = findScreen(laptop);
        if (screen && laptopScreen) {
          laptopScreen.colorSpace = THREE.SRGBColorSpace;
          laptopScreen.anisotropy = maxAnisotropy;
          // A copy, so the cached model keeps its own capture.
          const material = (screen.material as THREE.MeshBasicMaterial).clone();
          material.map = laptopScreen;
          screen.material = material;
          owned.push(material);
        }

        hinge = laptop.getObjectByName('LaptopHingePivot') ?? null;
        hingeOpen = hinge?.rotation.x ?? 0;

        const laptopMount = mountOnPivot(laptop);
        laptopMount.holder.position.set(LAPTOP_HOME.x, 0, LAPTOP_HOME.z);
        laptopMount.holder.rotation.y = LAPTOP_HOME.yaw;
        stage.add(laptopMount.holder);
        laptopSpin = { group: laptopMount.spin, yaw: 0, pitch: 0, velocity: 0 };

        const phoneMount = mountOnPivot(phone);
        phoneMount.holder.position.set(PHONE_HOME.x, 0, PHONE_HOME.z);
        phoneMount.holder.rotation.set(0, PHONE_HOME.yaw, PHONE_HOME.roll);
        phoneMount.holder.scale.setScalar(PHONE_HOME.scale);
        stage.add(phoneMount.holder);
        phoneSpin = { group: phoneMount.spin, yaw: 0, pitch: 0, velocity: 0 };
        spinList = [stageSpin, laptopSpin, phoneSpin];

        // Compile the shaders off the main thread where the browser allows it,
        // so the first frame of the entrance doesn't freeze the page.
        try {
          await renderer.compileAsync(scene, camera);
        } catch {
          // They compile on the first render instead.
        }
        if (disposed) return;
        if (!reduceMotion) entranceStart = performance.now();
        else markHeroSettled();
        setReady(true);
        requestRender();
      })
      .catch(() => {
        markHeroSettled();
        if (!disposed) onUnavailableRef.current();
      });

    return () => {
      disposed = true;
      if (frame !== 0) cancelAnimationFrame(frame);
      resizeObserver.disconnect();
      intersection.disconnect();
      canvas.removeEventListener('pointerdown', onPointerDown);
      canvas.removeEventListener('pointermove', onPointerMove);
      canvas.removeEventListener('pointerup', endDrag);
      canvas.removeEventListener('pointercancel', endDrag);
      canvas.removeEventListener('keydown', onKeyDown);
      for (const resource of owned) resource.dispose();
      envTarget.dispose();
      pmrem.dispose();
      renderer.dispose();
      // Free the GPU memory now rather than whenever the context is collected.
      renderer.forceContextLoss();
      canvas.remove();
    };
  }, [label]);

  return (
    <div className={`hero-devices-3d${ready ? ' is-ready' : ''}`} ref={mountRef}>
      <p className={`hero-devices-3d__hint${interacted ? ' is-hidden' : ''}`} aria-hidden={!ready}>
        <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
          <path d="M3 12a9 9 0 0 1 15.5-6.2L21 8" />
          <path d="M21 3v5h-5" />
          <path d="M21 12a9 9 0 0 1-15.5 6.2L3 16" />
          <path d="M3 21v-5h5" />
        </svg>
        Drag to rotate
      </p>
    </div>
  );
}

export default HeroDevices3D;
