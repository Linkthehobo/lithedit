$profileOptions = @{
    Terrain = '-ApplyLighting false'
    Preview = '-ApplyLighting true -VolumetricAmbient false -Shadows false -SuperSample false'
    Final = '-ApplyLighting true -VolumetricAmbient true -Shadows true -SuperSample true'
}
$profileTimeouts = @{ Terrain = 120; Preview = 600; Final = 3600 }
