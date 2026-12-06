import type { Object3D } from 'three';
import { GLTFLoader, type GLTF } from 'three/examples/jsm/loaders/GLTFLoader.js';

/*
 * Each model is fetched and parsed once per page, however many scenes show it
 * (the phone appears in the hero and in the tour). Every caller gets its own
 * clone: separate nodes it can move freely, sharing the geometry, materials
 * and textures. Shared resources stay cached for the life of the page, so a
 * scene must clone a material before changing it and must not dispose what it
 * did not create.
 */
const cache = new Map<string, Promise<GLTF>>();
let loader: GLTFLoader | null = null;

export function loadModel(url: string): Promise<Object3D> {
  let pending = cache.get(url);
  if (!pending) {
    loader ??= new GLTFLoader();
    pending = loader.loadAsync(url);
    // A failed load is not cached, so a later mount can retry.
    pending.catch(() => cache.delete(url));
    cache.set(url, pending);
  }
  return pending.then((gltf) => gltf.scene.clone(true));
}
