// GPU crowd animation for the DOTS benchmark: a vertex-animation texture (VAT) baked in the Editor from the NPC's Walk and Run clips.
// Every instance picks its clip and phase from a hash of its world position (no per-instance CPU data, so thousands of NPCs share one material and one draw batch).
// Position is read per vertex from the texture (two frames, linearly blended); normals stay in the bind pose (documented methodological difference).
// Forward-lit, one directional light + SH ambient, no shadows: the same lighting the GameObject benchmark uses (its sun has shadows off).
Shader "AssetForge/VatNpc"
{
    Properties
    {
        [MainTexture] _BaseMap("Base map", 2D) = "white" {}
        [MainColor] _BaseColor("Base color", Color) = (1,1,1,1)
        _VatTex("Vertex animation texture", 2D) = "black" {}
        _VatInfo("x vertices, y walk frames, z run frames, w frames per second", Vector) = (1,1,1,30)
        _VatWidth("VAT texture width", Float) = 4096
    }
    SubShader
    {
        Tags { "RenderType" = "Opaque" "RenderPipeline" = "UniversalPipeline" "Queue" = "Geometry" }
        Pass
        {
            Name "ForwardLit"
            Tags { "LightMode" = "UniversalForward" }
            HLSLPROGRAM
            #pragma target 4.5
            #pragma vertex vert
            #pragma fragment frag
            #pragma multi_compile _ DOTS_INSTANCING_ON
            #include "Packages/com.unity.render-pipelines.universal/ShaderLibrary/Core.hlsl"
            #include "Packages/com.unity.render-pipelines.universal/ShaderLibrary/Lighting.hlsl"

            TEXTURE2D(_BaseMap); SAMPLER(sampler_BaseMap);
            TEXTURE2D(_VatTex);

            CBUFFER_START(UnityPerMaterial)
                float4 _BaseMap_ST;
                half4 _BaseColor;
                float4 _VatInfo;
                float _VatWidth;
            CBUFFER_END

            struct Attributes
            {
                float3 positionOS : POSITION;
                float3 normalOS : NORMAL;
                float2 uv : TEXCOORD0;
                float2 vertexIndex : TEXCOORD1;   // x = original vertex index (copied into the baked mesh by the Editor builder)
                UNITY_VERTEX_INPUT_INSTANCE_ID
            };

            struct Varyings
            {
                float4 positionCS : SV_POSITION;
                float2 uv : TEXCOORD0;
                float3 normalWS : TEXCOORD1;
                UNITY_VERTEX_INPUT_INSTANCE_ID
            };

            float3 VatPosition(uint vertex, uint frame, uint baseFrame)
            {
                uint index = (baseFrame + frame) * (uint)_VatInfo.x + vertex;
                uint w = (uint)_VatWidth;
                return _VatTex.Load(int3(index % w, index / w, 0)).xyz;
            }

            Varyings vert(Attributes input)
            {
                Varyings output = (Varyings)0;
                UNITY_SETUP_INSTANCE_ID(input);
                UNITY_TRANSFER_INSTANCE_ID(input, output);
                float4x4 m = GetObjectToWorldMatrix();
                float h = frac(sin(dot(float2(m._m03, m._m23), float2(12.9898, 78.233))) * 43758.5453);
                bool run = h < 0.2;                                      // 1 in 5 runs, like the GameObject benchmark
                float frames = run ? _VatInfo.z : _VatInfo.y;
                uint baseFrame = run ? (uint)_VatInfo.y : 0u;
                float t = frac(_Time.y * (_VatInfo.w / frames) + frac(h * 7.31)) * frames;
                uint f0 = (uint)floor(t) % (uint)frames;
                uint f1 = (f0 + 1u) % (uint)frames;
                uint v = (uint)(input.vertexIndex.x + 0.5);
                float3 p = lerp(VatPosition(v, f0, baseFrame), VatPosition(v, f1, baseFrame), frac(t));
                output.positionCS = TransformObjectToHClip(p);
                output.uv = TRANSFORM_TEX(input.uv, _BaseMap);
                output.normalWS = TransformObjectToWorldNormal(input.normalOS);
                return output;
            }

            half4 frag(Varyings input) : SV_Target
            {
                UNITY_SETUP_INSTANCE_ID(input);
                half4 albedo = SAMPLE_TEXTURE2D(_BaseMap, sampler_BaseMap, input.uv) * _BaseColor;
                Light light = GetMainLight();
                half3 n = normalize(input.normalWS);
                half3 color = albedo.rgb * (light.color * saturate(dot(n, light.direction)) + SampleSH(n));
                return half4(color, 1);
            }
            ENDHLSL
        }
    }
}
