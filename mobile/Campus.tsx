import Svg, { Circle, G, Path, Rect } from 'react-native-svg';

const navy = '#282452';
const lavender = '#B6ADFF';

function Tree({ x, y }: { x: number; y: number }) {
  return <G transform={`translate(${x} ${y})`} stroke={navy} strokeWidth={2}>
    <Path d="M0 0 C-34 0 -9 -60 0 -60 C9 -60 34 0 0 0Z" fill="#D6F781" />
    <Path d="M0 20V-36 M0 -12L8 -22 M0 -21L-6 -28" fill="none" />
  </G>;
}

export default function Campus() {
  return <Svg viewBox="0 0 360 170" width="100%" height="100%">
    <Circle cx={239} cy={69} r={57} fill="#E0FA88" />
    <Path d="M0 154Q60 61 144 128T360 102V170H0" fill={lavender} />
    <G stroke={navy} strokeWidth={2} strokeLinejoin="round" fill="#FEFCF3">
      <Path d="M47 94H312V151H47Z" />
      <Path d="M40 96L66 73H295L320 96Z" fill="#8876FF" />
      {[57, 80, 103, 242, 265, 288].map(x => <Path key={x} d={`M${x} 139v-25a7 7 0 0 1 14 0v25Z`} fill={lavender} />)}
      <Path d="M150 87V43H210V87 M180 44V9L204 16L180 23" fill="#FEFCF3" />
      <Path d="M143 48L180 24L217 48Z" fill="#8876FF" />
      <Circle cx={180} cy={65} r={11} fill="#E0FA88" />
      <Path d="M180 57V65L186 68" fill="none" />
      <Rect x={128} y={92} width={104} height={59} />
      <Path d="M117 99L180 77L243 99Z" fill="#8876FF" />
      <Path d="M164 151V125A16 16 0 0 1 196 125V151Z" fill={navy} />
      {[136, 150, 202, 216].map(x => <Rect key={x} x={x} y={100} width={8} height={51} fill={lavender} />)}
      <Path d="M121 151H239V157H121Z M112 157H248V163H112Z" />
      <Path d="M23 151H120M241 151H337M86 163H274 M74 42q6 -5 11 2q3 -9 11 -6 M101 26q5 -3 9 2q4 -6 9 -4" fill="none" strokeLinecap="round" />
    </G>
    <Tree x={40} y={131} /><Tree x={318} y={131} />
  </Svg>;
}
