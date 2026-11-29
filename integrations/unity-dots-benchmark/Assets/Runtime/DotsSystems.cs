using Unity.Burst;
using Unity.Collections;
using Unity.Entities;
using Unity.Mathematics;
using Unity.Rendering;
using Unity.Transforms;

// ECS side of the DOTS benchmark: per-frame vehicle motion and dynamic LOD selection, both Burst + multithreaded jobs over entity chunks.
// Static buildings and NPCs have no per-frame CPU work except LOD selection (NPC animation runs on the GPU: vertex-animation texture in the VatNpc shader).

public struct CityView : IComponentData
{
    public float3 position;
    public float tanHalfFov;
    public int forcedLod;                // -1 = automatic, 0 = force LOD0 (the "no-lods" mode)
    public float angle;                  // benchmark phase (radians) driving the vehicles
}

public struct LodLevel { public float threshold; public int mesh, material; }

public struct LodTableBlob { public BlobArray<int> start; public BlobArray<int> count; public BlobArray<LodLevel> levels; }
public struct LodTable : IComponentData { public BlobAssetReference<LodTableBlob> value; }

public struct LodItem : IComponentData
{
    public int kind;
    public float size;
    public float3 reference;             // local reference point
    public int current;                  // -2 = unset, -1 = culled, >=0 level index
}

public struct VehicleMotion : IComponentData { public float3 origin; public int index; public float4x4 child; }

[BurstCompile]
public partial struct VehicleMotionJob : IJobEntity
{
    public float angle;
    void Execute(in VehicleMotion v, ref LocalToWorld ltw)
    {
        var t = angle * 2 + v.index * .39f;
        var radius = 1.3f + (v.index % 3) * .2f;
        var pos = v.origin + new float3(math.cos(t) * radius, 0, math.sin(t) * radius);
        var rot = quaternion.LookRotationSafe(new float3(-math.sin(t), 0, math.cos(t)), math.up());
        ltw.Value = math.mul(float4x4.TRS(pos, rot, new float3(1)), v.child);
    }
}

[BurstCompile]
public partial struct LodSelectJob : IJobEntity
{
    [ReadOnly] public BlobAssetReference<LodTableBlob> table;
    public CityView view;
    void Execute(ref LodItem item, in LocalToWorld ltw, ref MaterialMeshInfo info, EnabledRefRW<MaterialMeshInfo> enabled)
    {
        ref var t = ref table.Value;
        var first = t.start[item.kind];
        var n = t.count[item.kind];
        var pivot = math.transform(ltw.Value, item.reference);
        var distance = math.max(.01f, math.distance(view.position, pivot));
        var relative = item.size / (2f * distance * view.tanHalfFov);
        var level = -1;
        if (view.forcedLod == 0) level = 0;
        else
            for (var i = 0; i < n; i++)
                if (relative >= t.levels[first + i].threshold) { level = i; break; }
        // Like a LODGroup: below the last threshold nothing is drawn; above the first one the first level is used.
        if (view.forcedLod != 0 && level < 0 && relative >= t.levels[first + n - 1].threshold) level = n - 1;
        if (level == item.current) return;
        item.current = level;
        if (level < 0) { enabled.ValueRW = false; return; }
        var l = t.levels[first + level];
        info = MaterialMeshInfo.FromRenderMeshArrayIndices(l.material, l.mesh);
        enabled.ValueRW = true;
    }
}

[BurstCompile]
[UpdateInGroup(typeof(SimulationSystemGroup))]
public partial struct CityBenchSystem : ISystem
{
    [BurstCompile]
    public void OnCreate(ref SystemState state)
    {
        state.RequireForUpdate<CityView>();
        state.RequireForUpdate<LodTable>();
    }

    [BurstCompile]
    public void OnUpdate(ref SystemState state)
    {
        var view = SystemAPI.GetSingleton<CityView>();
        var table = SystemAPI.GetSingleton<LodTable>().value;
        // Vehicle LocalToWorld first, LOD selection second (it reads the vehicle's new position); the dependency is chained automatically.
        new VehicleMotionJob { angle = view.angle }.ScheduleParallel();
        new LodSelectJob { table = table, view = view }.ScheduleParallel();
    }
}
