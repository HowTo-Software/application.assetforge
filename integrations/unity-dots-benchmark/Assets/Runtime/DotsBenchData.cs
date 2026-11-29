using System;
using UnityEngine;

/// <summary>
/// Build-time description of the city assets for the DOTS benchmark. The Editor builder fills it from the SAME imported prefabs the GameObject benchmark uses
/// (AssetForge importer output), so both architectures render the same meshes, materials and LOD thresholds.
/// </summary>
public sealed class DotsBenchData : MonoBehaviour
{
    [Serializable] public struct Level
    {
        public float threshold;          // LODGroup screenRelativeTransitionHeight (below the LAST level the object is culled, like a LODGroup)
        public int mesh, material;       // indices into the RenderMeshArray built from `meshes` / `materials`
    }

    [Serializable] public sealed class Kind
    {
        public string name;              // building | vehicle | npc
        public float size;               // LODGroup.size (largest bounds extent) - same quantity Unity uses for the screen-relative height
        public Vector3 reference;        // LODGroup.localReferencePoint
        public Matrix4x4 child;          // renderer local-to-root matrix (usually identity; the FBX skin node carries the unit scale)
        public Level[] levels;
    }

    [Serializable] public sealed class Scenario { public string name; public int buildings, npcs, vehicles; }

    public string profile;
    public Scenario[] scenarios;
    public Mesh[] meshes;
    public Material[] materials;
    public Kind[] kinds;                 // 0 building, 1 vehicle, 2 npc
    public Material ground;
    public int npcWalkFrames, npcRunFrames;
}
