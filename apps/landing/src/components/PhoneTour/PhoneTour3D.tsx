import { useEffect, useRef } from 'react';
import * as THREE from 'three';
import { RoomEnvironment } from 'three/examples/jsm/environments/RoomEnvironment.js';
import { loadModel } from '../three/loadModel';
import { SPOT_PAD, TOUR_SCREEN, TOUR_SCREEN_URL, springStep, type ScreenRect } from './tourScreen';

const PHONE_URL = new URL('../../Multimedia/helix-telefono-space-black.glb', import.meta.url).href;

const FOV = 22;
const ELEVATION = THREE.MathUtils.degToRad(5);
const FIT = 0.86; // share of the view the phone fills in the overview
const FOCUS_PULL = 0.55; // how far the camera target moves toward the described part
const FOCUS_ZOOM = 0.8; // distance multiplier while a part is described
const PHONE_YAW = -0.24;
const PHONE_YAW_FOCUSED = -0.12;
const CAMERA_OMEGA = 6; // spring stiffness, 1/s: ~1 s to settle
const SPOT_OMEGA = 10; // ~0.6 s

/*
 * The spotlight is drawn by the screen's own shader: the screenshot is uploaded
 * once, and moving the spotlight only changes four numbers per frame.
 * Everything outside the rounded rect is dimmed and the edge gets an accent ring
 * with a soft glow. Pixel units are the screenshot's.
 */
const SPOT_DECLARATIONS = /* glsl */ `
uniform vec4 uSpot;
uniform float uDim;
uniform vec2 uScreen;
float tourRoundRect( vec2 p, vec2 b, float r ) {
  vec2 q = abs( p ) - b + r;
  return length( max( q, 0.0 ) ) + min( max( q.x, q.y ), 0.0 ) - r;
}
`;

const SPOT_FRAGMENT = /* glsl */ `
#ifdef USE_MAP
if ( uDim > 0.001 ) {
  vec2 px = vec2( vMapUv.x, 1.0 - vMapUv.y ) * uScreen;
  vec2 hs = uSpot.zw * 0.5;
  float d = tourRoundRect( px - uSpot.xy - hs, hs, min( 28.0, hs.y ) );
  float aa = max( fwidth( d ), 0.0001 );
  float outside = smoothstep( -aa, aa, d );
  vec3 accent = vec3( 1.0, 0.347, 0.0116 );
  diffuseColor.rgb *= mix( 1.0, 0.1, uDim * outside );
  diffuseColor.rgb += accent * ( exp( -max( d, 0.0 ) / 8.0 ) * outside * 0.3 * uDim );
  float halfWidth = max( 1.5, aa * 0.75 );
  float ring = 1.0 - smoothstep( halfWidth - aa, halfWidth + aa, abs( d ) );
  diffuseColor.rgb = mix( diffuseColor.rgb, accent, ring * uDim );
}
#endif
`;

type Channel = { value: number; velocity: number; target: number };
const channel = (value: number): Channel => ({ value, velocity: 0, target: value });

type PhoneTour3DProps = {
  /** The part being described, in screenshot pixels; `null` for the overview. */
  spot: ScreenRect | null;
  label: string;
  onUnavailable: () => void;
};

export function PhoneTour3D({ spot, label, onUnavailable }: PhoneTour3DProps) {
  const mountRef = useRef<HTMLDivElement>(null);
  const spotRef = useRef(spot);
  const wakeRef = useRef<() => void>(() => undefined);
  const onUnavailableRef = useRef(onUnavailable);
  onUnavailableRef.current = onUnavailable;

  useEffect(() => {
    spotRef.current = spot;
    wakeRef.current();
  }, [spot]);

  useEffect(() => {
    const mount = mountRef.current;
    if (!mount) return;
    const reduceMotion = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches ?? false;
    let disposed = false;

    let renderer: THREE.WebGLRenderer;
    try {
      renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
    } catch {
      onUnavailableRef.current();
      return;
    }
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    renderer.setClearColor(0x000000, 0);
    renderer.outputColorSpace = THREE.SRGBColorSpace;
    renderer.toneMapping = THREE.NeutralToneMapping;
    renderer.toneMappingExposure = 1.05;
    const canvas = renderer.domElement;
    canvas.className = 'phone-tour-3d__canvas';
    canvas.setAttribute('role', 'img');
    canvas.setAttribute('aria-label', label);
    mount.appendChild(canvas);

    const scene = new THREE.Scene();
    const pmrem = new THREE.PMREMGenerator(renderer);
    const envTarget = pmrem.fromScene(new RoomEnvironment(), 0.04);
    scene.environment = envTarget.texture;
    scene.environmentIntensity = 0.45;

    const key = new THREE.DirectionalLight(0xffffff, 1.3);
    key.position.set(-4, 6, 7);
    scene.add(key);
    const rim = new THREE.DirectionalLight(0xff9f1c, 1.4);
    rim.position.set(6, 2, -5);
    scene.add(rim);

    const camera = new THREE.PerspectiveCamera(FOV, 1, 0.1, 100);
    const holder = new THREE.Group();
    holder.rotation.y = PHONE_YAW;
    scene.add(holder);

    const spotUniforms = {
      uSpot: { value: new THREE.Vector4(0, 0, TOUR_SCREEN.width, TOUR_SCREEN.height) },
      uDim: { value: 0 },
      uScreen: { value: new THREE.Vector2(TOUR_SCREEN.width, TOUR_SCREEN.height) },
    };

    let screenMesh: THREE.Mesh | null = null;
    const phoneSize = new THREE.Vector3(1, 2, 0.1);
    let baseDistance = 6;
    let ready = false;

    // Everything that moves is a spring channel; targets change with the step.
    const look = { x: channel(0), y: channel(0), z: channel(0) };
    const distance = channel(6);
    const yaw = channel(PHONE_YAW);
    const rect = {
      x: channel(0),
      y: channel(0),
      w: channel(TOUR_SCREEN.width),
      h: channel(TOUR_SCREEN.height),
    };
    const dim = channel(0);
    const cameraChannels = [look.x, look.y, look.z, distance, yaw];
    const spotChannels = [rect.x, rect.y, rect.w, rect.h, dim];

    const point = new THREE.Vector3();
    const screenPoint = (px: number, py: number) => {
      if (!screenMesh) return point.set(0, 0, 0);
      const box = screenMesh.geometry.boundingBox!;
      point.set(
        THREE.MathUtils.lerp(box.min.x, box.max.x, px / TOUR_SCREEN.width),
        THREE.MathUtils.lerp(box.max.y, box.min.y, py / TOUR_SCREEN.height),
        box.max.z,
      );
      return screenMesh.localToWorld(point);
    };

    const fitDistance = () => {
      const half = THREE.MathUtils.degToRad(FOV / 2);
      const byHeight = phoneSize.y / (2 * Math.tan(half) * FIT);
      const byWidth = phoneSize.x / (2 * Math.tan(half) * camera.aspect * FIT);
      return Math.max(byHeight, byWidth) + phoneSize.z;
    };

    /** Sets every channel's target from the current step. */
    const aim = () => {
      const part = spotRef.current;
      if (!part) {
        look.x.target = 0;
        look.y.target = 0;
        look.z.target = 0;
        distance.target = baseDistance;
        yaw.target = PHONE_YAW;
        dim.target = 0; // fade out where it is
        return;
      }
      rect.x.target = part.x - SPOT_PAD;
      rect.y.target = part.y - SPOT_PAD;
      rect.w.target = part.w + SPOT_PAD * 2;
      rect.h.target = part.h + SPOT_PAD * 2;
      dim.target = 1;
      // Aim at the part as it will sit once the phone has turned.
      holder.rotation.y = PHONE_YAW_FOCUSED;
      holder.updateMatrixWorld(true);
      const p = screenPoint(part.x + part.w / 2, part.y + part.h / 2);
      look.x.target = p.x * FOCUS_PULL;
      look.y.target = p.y * FOCUS_PULL;
      look.z.target = p.z * FOCUS_PULL;
      holder.rotation.y = yaw.value;
      holder.updateMatrixWorld(true);
      distance.target = baseDistance * FOCUS_ZOOM;
      yaw.target = PHONE_YAW_FOCUSED;
    };

    const snap = (channels: Channel[]) => {
      for (const c of channels) {
        c.value = c.target;
        c.velocity = 0;
      }
    };

    /** Advances channels by dt; returns whether any is still moving. */
    const advance = (channels: Channel[], omega: number, dt: number, epsilon: number) => {
      if (reduceMotion) {
        snap(channels);
        return false;
      }
      let moving = false;
      for (const c of channels) {
        [c.value, c.velocity] = springStep(c.value, c.velocity, c.target, omega, dt);
        if (Math.abs(c.value - c.target) < epsilon && Math.abs(c.velocity) < epsilon * 10) {
          c.value = c.target;
          c.velocity = 0;
        } else {
          moving = true;
        }
      }
      return moving;
    };

    const apply = () => {
      holder.rotation.y = yaw.value;
      camera.position.set(
        look.x.value,
        look.y.value + Math.sin(ELEVATION) * distance.value,
        look.z.value + Math.cos(ELEVATION) * distance.value,
      );
      camera.lookAt(look.x.value, look.y.value, look.z.value);
      spotUniforms.uSpot.value.set(rect.x.value, rect.y.value, rect.w.value, rect.h.value);
      spotUniforms.uDim.value = dim.value;
    };

    let frame = 0;
    let last = 0;
    let visible = true;
    const step = (now: number) => {
      frame = 0;
      const dt = last === 0 ? 1 / 60 : Math.min(0.05, (now - last) / 1000);
      last = now;
      let moving = false;
      if (ready) {
        const cameraMoving = advance(cameraChannels, CAMERA_OMEGA, dt, 0.0002);
        const spotMoving = advance(spotChannels, SPOT_OMEGA, dt, 0.05);
        moving = cameraMoving || spotMoving;
        apply();
      }
      renderer.render(scene, camera);
      if (moving && visible) frame = requestAnimationFrame(step);
      else last = 0;
    };
    const requestRender = () => {
      if (frame === 0 && !disposed) frame = requestAnimationFrame(step);
    };
    wakeRef.current = () => {
      if (ready) aim();
      requestRender();
    };

    const resize = () => {
      const { width, height } = mount.getBoundingClientRect();
      if (width === 0 || height === 0) return;
      renderer.setSize(width, height, false);
      camera.aspect = width / height;
      camera.updateProjectionMatrix();
      if (ready) {
        baseDistance = fitDistance();
        aim();
        snap([distance]);
        apply();
      }
      requestRender();
    };
    const resizeObserver = new ResizeObserver(resize);
    resizeObserver.observe(mount);

    const intersection = new IntersectionObserver(([entry]) => {
      visible = entry.isIntersecting;
      if (visible) requestRender();
    });
    intersection.observe(mount);

    // What this scene creates, and so frees on unmount; the model itself is shared with the hero.
    const owned: { dispose: () => void }[] = [];

    Promise.all([loadModel(PHONE_URL), new THREE.TextureLoader().loadAsync(TOUR_SCREEN_URL)])
      .then(async ([phone, screenTexture]) => {
        owned.push(screenTexture);
        if (disposed) return;
        screenTexture.colorSpace = THREE.SRGBColorSpace;
        screenTexture.anisotropy = renderer.capabilities.getMaxAnisotropy();

        phone.traverse((node) => {
          const mesh = node as THREE.Mesh;
          if (!mesh.isMesh) return;
          const original = mesh.material as THREE.MeshBasicMaterial;
          // The opaque unlit textured surface is the screen. Work on a copy:
          // the hero's phone shares the original.
          if (original.isMeshBasicMaterial && original.map && !original.transparent) {
            const material = original.clone();
            mesh.material = material;
            owned.push(material);
            material.map = screenTexture;
            material.toneMapped = false;
            material.onBeforeCompile = (shader) => {
              Object.assign(shader.uniforms, spotUniforms);
              shader.fragmentShader = shader.fragmentShader
                .replace('#include <common>', `#include <common>\n${SPOT_DECLARATIONS}`)
                .replace('#include <map_fragment>', `#include <map_fragment>\n${SPOT_FRAGMENT}`);
            };
            material.customProgramCacheKey = () => 'phone-tour-spotlight';
            material.needsUpdate = true;
            mesh.geometry.computeBoundingBox();
            screenMesh = mesh;
          }
        });
        holder.add(phone);

        // Centre the phone on the origin so it turns about its own middle.
        holder.rotation.y = 0;
        holder.updateMatrixWorld(true);
        const box = new THREE.Box3().setFromObject(phone);
        phone.position.sub(box.getCenter(new THREE.Vector3()));
        box.getSize(phoneSize);
        holder.rotation.y = PHONE_YAW;
        holder.updateMatrixWorld(true);

        baseDistance = fitDistance();
        ready = true;
        aim();
        snap([...cameraChannels, ...spotChannels]);
        apply();

        // Compile the shaders before the first visible frame so the reveal doesn't hitch.
        try {
          await renderer.compileAsync(scene, camera);
        } catch {
          // Compiles on first render instead.
        }
        if (disposed) return;
        mount.classList.add('is-ready');
        resize();
      })
      .catch(() => {
        if (!disposed) onUnavailableRef.current();
      });

    return () => {
      disposed = true;
      wakeRef.current = () => undefined;
      if (frame !== 0) cancelAnimationFrame(frame);
      resizeObserver.disconnect();
      intersection.disconnect();
      for (const resource of owned) resource.dispose();
      envTarget.dispose();
      pmrem.dispose();
      renderer.dispose();
      // Free the GPU memory now rather than whenever the context is collected.
      renderer.forceContextLoss();
      canvas.remove();
    };
  }, [label]);

  return <div className="phone-tour-3d" ref={mountRef} />;
}

export default PhoneTour3D;
