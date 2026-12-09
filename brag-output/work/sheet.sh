rm -rf stills; timeout 200 node render.mjs "$@" || exit 1
F=node_modules/ffmpeg-static/ffmpeg; in=(); fc=""; lbl=""; lay=""; i=0
for t in "$@"; do in+=(-i "stills/t$t.png"); fc+="[$i]scale=960:540[v$i];"; lbl+="[v$i]"; lay+="$((i%2*960))_$((i/2*540))|"; i=$((i+1)); done
$F -loglevel error -y "${in[@]}" -filter_complex "${fc}${lbl}xstack=inputs=$i:layout=${lay%|}:fill=black" -frames:v 1 sheet.png
