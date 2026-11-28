using System;
using System.Collections.Generic;
using UnityEngine;

public sealed class CityBenchScene : MonoBehaviour
{
    [Serializable] public sealed class Wheel
    {
        public Transform part;
        public Vector3 axis;
        public float radius;
        [NonSerialized] public Quaternion rest;
    }

    [Serializable] public sealed class Vehicle
    {
        public Transform root;
        public Vector3 origin;
        public Wheel[] wheels;
    }

    public Camera view;
    public GameObject bakeOccluders;
    public GameObject[] buildings;
    public Animation[] npcs;
    public Vehicle[] vehicles;
    public float span;
    public long occlusionBytes;

    public void Configure(string mode)
    {
        bakeOccluders.SetActive(false);
        view.useOcclusionCulling = mode == "occlusion";
        view.fieldOfView = mode == "narrow-frustum" ? 28 : 44;
        foreach (var group in GetComponentsInChildren<LODGroup>())
            group.ForceLOD(mode == "no-lods" ? 0 : -1);
        var materials = new HashSet<Material>();
        foreach (var renderer in GetComponentsInChildren<MeshRenderer>())
        foreach (var material in renderer.sharedMaterials)
            if (material != null && materials.Add(material)) material.enableInstancing = mode == "instancing";
        for (var i = 0; i < npcs.Length; i++)
        {
            var clip = i % 5 == 0 ? "Run" : "Walk";
            var state = npcs[i][clip];
            state.wrapMode = WrapMode.Loop;
            npcs[i].Play(clip);
            state.time = state.length * ((i * .618f) % 1);
        }
        foreach (var vehicle in vehicles)
        foreach (var wheel in vehicle.wheels) wheel.rest = wheel.part.localRotation;
    }

    public void Step(float phase)
    {
        var angle = phase * Mathf.PI * 2;
        var zoom = Mathf.Lerp(Mathf.Max(72, span * .76f), 21, (1 - Mathf.Cos(angle)) * .5f);
        var target = new Vector3(Mathf.Sin(angle) * span * .16f, 1, Mathf.Sin(angle * 2) * span * .15f);
        view.transform.position = target + Quaternion.Euler(0, 30 + Mathf.Sin(angle) * 37, 0) *
            new Vector3(0, zoom * .73f, -zoom);
        view.transform.LookAt(target);
        for (var i = 0; i < vehicles.Length; i++)
        {
            var vehicle = vehicles[i];
            var t = angle * 2 + i * .39f;
            var radius = 1.3f + (i % 3) * .2f;
            vehicle.root.position = vehicle.origin + new Vector3(Mathf.Cos(t) * radius, 0, Mathf.Sin(t) * radius);
            vehicle.root.rotation = Quaternion.LookRotation(new Vector3(-Mathf.Sin(t), 0, Mathf.Cos(t)));
            foreach (var wheel in vehicle.wheels)
                wheel.part.localRotation = wheel.rest * Quaternion.AngleAxis(-t * radius * Mathf.Rad2Deg / wheel.radius, wheel.axis);
        }
    }

    public int FrustumCount()
    {
        var planes = GeometryUtility.CalculateFrustumPlanes(view);
        var count = 0;
        foreach (var item in buildings) if (Inside(item.transform, planes)) count++;
        foreach (var item in npcs) if (Inside(item.transform, planes)) count++;
        foreach (var item in vehicles) if (Inside(item.root, planes)) count++;
        return count;
    }

    private static bool Inside(Transform item, Plane[] planes)
    {
        var bounds = new Bounds(item.position, Vector3.zero);
        foreach (var renderer in item.GetComponentsInChildren<Renderer>()) bounds.Encapsulate(renderer.bounds);
        return GeometryUtility.TestPlanesAABB(planes, bounds);
    }
}
