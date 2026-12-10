#!/bin/zsh
# Rebuild the sliced test-kit plates from the exported STLs (run after test_kit.py has exported in Fusion).
# 1 copy STLs with plate + material in the name -> print/
# 2 lay each part on its print face (Blender)  -> print/oriented/
# 3 place parts on the 256 mm bed with >= 12 mm gaps -> print/placed/
# 4 slice with flattened Bambu A1 profiles      -> print/sliced/*.3mf
set -e
KIT=${0:A:h}
CASE=$KIT/..
P=$KIT/print
mkdir -p $P/oriented $P/placed $P/sliced
for f in TK1_Front_slice TK4_Display_tab TK5_Dial_hub TK6_Keeper_post TK7_Screw_and_fit_coupon TK8_Screw_lid; do cp $KIT/$f.stl $P/Plate1_PETG_$f.stl; done
for f in TK1_Front_slice TK5_Dial_hub TK6_Keeper_post TK7_Screw_and_fit_coupon; do cp $KIT/$f.stl $P/Plate5_PLA_$f.stl; done
cp $KIT/TK3_Key_strip.stl $P/Plate4_PLA_TK3_Key_strip.stl
for f in 45 65 85; do cp $KIT/Key_Membrane_F$f.stl $P/Plate4b_TPU95A_Membrane_F$f.stl; done   # snap edge 0.45 / 0.65 / 0.85 mm
cp $KIT/TK2_Camera_end.stl $P/Plate2_PLA_TK2_Camera_end.stl
for f in Camera_Drum Servo_Bracket; do cp $CASE/$f.stl $P/Plate2_PLA_$f.stl; cp $CASE/$f.stl $CASE/$f.step $KIT/; done
cp $CASE/Key_Membrane.stl $CASE/Key_Membrane.step $KIT/
# Plate 6 = Plate 5 + Plate 2 on one PLA plate (one long print, no filament swap)
for f in TK1_Front_slice TK5_Dial_hub TK6_Keeper_post TK7_Screw_and_fit_coupon; do cp $P/Plate5_PLA_$f.stl $P/Plate6_PLA_$f.stl; done
for f in TK2_Camera_end Camera_Drum Servo_Bracket; do cp $P/Plate2_PLA_$f.stl $P/Plate6_PLA_$f.stl; done
cp $P/Plate4_PLA_TK3_Key_strip.stl $P/Plate6_PLA_TK3_Key_strip.stl
# Plate 7 = camera end with the horn clearance groove + looser dial hub
cp $KIT/TK2_Camera_end.stl $P/Plate7_PLA_TK2_Camera_end.stl; cp $KIT/TK5_Dial_hub.stl $P/Plate7_PLA_TK5_Dial_hub.stl; cp $CASE/Camera_Drum.stl $P/Plate7_PLA_Camera_Drum.stl; cp $CASE/Camera_Drum_Lid.stl $P/Plate7_PLA_Camera_Drum_Lid.stl
cp $CASE/Camera_Drum.stl $P/Plate8_PLA_Camera_Drum.stl; cp $CASE/Camera_Drum_Lid.stl $P/Plate8_PLA_Camera_Drum_Lid.stl
# FULL CASE (final print estimate): A = body (front face down, tree supports), B = back plate + dial + drum + lid + bracket, C = membrane (TPU)
cp $CASE/Case_Body.stl $P/FullA_PLA_Case_Body.stl
for f in Back_Plate Dial_Knob Camera_Drum Camera_Drum_Lid Servo_Bracket; do cp $CASE/$f.stl $P/FullB_PLA_$f.stl; done
cp $CASE/Key_Membrane.stl $P/FullC_TPU95A_Key_Membrane.stl
# one big plate: body + back plate + drum + lid + bracket (the 58 mm dial doesn't fit beside them -> its own plate)
for f in Case_Body Back_Plate Camera_Drum Camera_Drum_Lid Servo_Bracket; do cp $CASE/$f.stl $P/FullAB_PLA_$f.stl; done
cp $CASE/Dial_Knob.stl $P/FullD_PLA_Dial_Knob.stl
for f in Servo_Bracket Dial_Knob; do cp $CASE/$f.stl $P/FullE_PLA_$f.stl; done   # reprint: servo bracket + dial
# Plate 9 = everything still to test: new camera end (unibody face, flush corner) + drum + snap lid + shorter keeper post
cp $KIT/TK2_Camera_end.stl $P/Plate9_PLA_TK2_Camera_end.stl; cp $CASE/Camera_Drum.stl $P/Plate9_PLA_Camera_Drum.stl; cp $CASE/Camera_Drum_Lid.stl $P/Plate9_PLA_Camera_Drum_Lid.stl; cp $KIT/TK6_Keeper_post.stl $P/Plate9_PLA_TK6_Keeper_post.stl
(cd $KIT && /Applications/Blender.app/Contents/MacOS/Blender -b -P lay_flat.py 2>&1 | grep -E '^Plate')
python3 $KIT/place.py $P
S=/Applications/BambuStudio.app/Contents/MacOS/BambuStudio
PR=$P/profiles
slice() {
  local out=$1 proc=$2 fil=$3; shift 3
  (cd $P/placed && $S --orient 0 --arrange 0 --load-settings "$PR/machine.json;$PR/$proc" --load-filaments "$PR/$fil" \
     --slice 0 --outputdir $P/sliced --export-3mf $out "$@" >/dev/null 2>&1)
  python3 -c "
import json; d=json.load(open('$P/sliced/result.json'))
pl=d['sliced_plates'][0]; t=pl['main_predication']
print('%-34s %dh%02dm %5.1f g' % ('$out', t//3600, (t%3600)//60, sum(f['total_used_g'] for f in pl['filaments'])))"
}
slice Plate1_PETG_quick_fits.3mf process.json petg.json Plate1_PETG_TK1_Front_slice.stl Plate1_PETG_TK4_Display_tab.stl \
  Plate1_PETG_TK5_Dial_hub.stl Plate1_PETG_TK6_Keeper_post.stl Plate1_PETG_TK7_Screw_and_fit_coupon.stl Plate1_PETG_TK8_Screw_lid.stl
slice Plate4_PLA_key_strip.3mf process.json pla.json Plate4_PLA_TK3_Key_strip.stl
slice Plate4b_TPU95A_membranes.3mf process.json tpu.json Plate4b_TPU95A_Membrane_F45.stl Plate4b_TPU95A_Membrane_F65.stl Plate4b_TPU95A_Membrane_F85.stl
slice Plate2_PLA_camera_end.3mf process_supports.json pla.json Plate2_PLA_TK2_Camera_end.stl Plate2_PLA_Camera_Drum.stl Plate2_PLA_Servo_Bracket.stl
slice Plate5_PLA_retest.3mf process.json pla.json Plate5_PLA_TK1_Front_slice.stl Plate5_PLA_TK5_Dial_hub.stl Plate5_PLA_TK6_Keeper_post.stl Plate5_PLA_TK7_Screw_and_fit_coupon.stl
slice Plate6_PLA_keys_retest_camera_end.3mf process_supports.json pla.json Plate6_PLA_TK1_Front_slice.stl Plate6_PLA_TK5_Dial_hub.stl Plate6_PLA_TK6_Keeper_post.stl Plate6_PLA_TK7_Screw_and_fit_coupon.stl Plate6_PLA_TK2_Camera_end.stl Plate6_PLA_Camera_Drum.stl Plate6_PLA_Servo_Bracket.stl Plate6_PLA_TK3_Key_strip.stl
slice Plate7_PLA_camera_end_v2.3mf process_supports.json pla.json Plate7_PLA_TK2_Camera_end.stl Plate7_PLA_TK5_Dial_hub.stl Plate7_PLA_Camera_Drum.stl Plate7_PLA_Camera_Drum_Lid.stl
slice Plate8_PLA_drum_and_lid.3mf process.json pla.json Plate8_PLA_Camera_Drum.stl Plate8_PLA_Camera_Drum_Lid.stl
slice Plate9_PLA_left_to_test.3mf process_supports.json pla.json Plate9_PLA_TK2_Camera_end.stl Plate9_PLA_Camera_Drum.stl Plate9_PLA_Camera_Drum_Lid.stl Plate9_PLA_TK6_Keeper_post.stl
slice FullA_PLA_case_body.3mf process_supports.json pla.json FullA_PLA_Case_Body.stl
slice FullB_PLA_back_plate_and_parts.3mf process_supports.json pla.json FullB_PLA_Back_Plate.stl FullB_PLA_Dial_Knob.stl FullB_PLA_Camera_Drum.stl FullB_PLA_Camera_Drum_Lid.stl FullB_PLA_Servo_Bracket.stl
slice FullAB_PLA_case_and_parts.3mf process_supports.json pla.json FullAB_PLA_Case_Body.stl FullAB_PLA_Back_Plate.stl FullAB_PLA_Camera_Drum.stl FullAB_PLA_Camera_Drum_Lid.stl FullAB_PLA_Servo_Bracket.stl
slice FullD_PLA_dial.3mf process.json pla.json FullD_PLA_Dial_Knob.stl
slice FullE_PLA_bracket_and_dial.3mf process_supports.json pla.json FullE_PLA_Servo_Bracket.stl FullE_PLA_Dial_Knob.stl
slice FullC_TPU95A_membrane.3mf process.json tpu.json FullC_TPU95A_Key_Membrane.stl
rm -f $P/sliced/plate_1.gcode $P/sliced/result.json
