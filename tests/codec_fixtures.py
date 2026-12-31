"""Frames that libzstd 1.5 (levels 19 and 3) and ffmpeg's FLAC encoder made from the plain bytes of test_codec_frames.

`TEXT` and `SKEWED` are Zstandard frames, `FLAC` is one bare FLAC frame of 1176 stereo samples.
"""

from __future__ import annotations

import base64

TEXT = base64.b85decode(
    "D77#BU^Edm69A@OKNXOhb6e?EzTtx1X}No4_m*STKPUl405kwI0M;t%q;5mc%rjSHC_LlDXWaX)-^|8}qc-WZbXVaJN&48y9L`?="
    "0SyKY4+9Ma3JVAT0gyl-z~BIIumBJM3=0kf1`PpUaI<);x+$yPidKj^q&Xp>kZSh9kvnAUkk+?#>qfdbmokwP`S69YFeZER=2+0`"
    "SXK>ZRfiDgBk|i}<5#SrvL0fI!@9Y}W+&-sa*zja&L*s=EhAM<sHBh2A>VS%>QBcq$4h0;N)I0M^{?d2qH3F7Vi%#K^D_@+Uc3uh"
    "$&Iga(=TWic3t%1Go3}l2r`+OR%otBqXU5Rs3BC|uIzWPEEJ)g10o1W2oMZ{kxUlE$NFzSxxFFyjj@y9#<|m~2fsy`Q8u;6;wu(E"
    "6HVCzInP|$xnVVIcZJ9isfP#UHo7;^whDsa;CwGm69a;p+Tc-LXLwkL+gKOvk8_iht-xBWB2LT@1tY2|8-?A<QP-XHo88_D`92?y"
    "h>`F3e}bS97;$}C(iB{$@0>)*p-4$Ajv<@WZ1Yf$K%6qZuST}iU=fv{OGGgtht;qYw&KKK<mwrS){y{z4AEzZe+F7sxi@velO6!z"
    "oMLOG+~7?WRKp_sU91u%8plY*WCl-r8&4vpe3CZOKV%@y{Le=<?B}QvyN$-m*e3=SadkLFNRXI!3gvDpDD88(otP$Km_t)B<W=E1"
    "G-yNxBBuR~N2D+F#l2WW9%$<BhpMyofw@pFoDq4CmfcFHyY<L@`fle@51PK)C#dAXe0s(wrhJ*0)B;u&"
)

SKEWED = base64.b85decode(
    "D77#BV7Lk;EC9M|01S&nL_;$&F}VP}0KWhcNH}*BuWUh`nzm<hxJ2jC?b{o@jR1L-#R9yZ(j@e{XfrKYE`&6_E`ZVeCIy)Yvqbr}"
    "63aindf`MeIKtl;6n$ocXl%a$Ghvgz3q+0S&CU!o-CLn@Yp{!w8Opi>6vC|dBI4LO37@v(xv=!YBfCH|FHTZ`OC@&mRWkmvC2V{<"
    "7XnSPfZ9Z(<Y^BX*9tc-%8@F+`v+0zcQg{J1ly0j@)H!7u<2JgXL1H2NO?V*@tySoE_H!|9_L``8~{ww5g>jLnA#{I4wBOiz!~n`"
    "Ci0Hl=7LRgstS@(<}{w2jExv6`ne|tp#I-A#w772%%$G46|VPMiQsMb9WNt`Blgl0Sj3!>R9Pc7KgLaVMmKvDo`@koD8(QA3J@to"
    "*fIeAZ&G!C6-$g?6=Sz9feGUQ!LLX?&cdDyO}>5l4-L&*6lhMa73wm_&A??((;xG%9S!C25WX!SWb%D2)*Ez3?Ao=1%|Z@m6j5^r"
    "0;Cxbc?-16#A|TH(ycYMkSgIRQ4uCq;=l%L2e2bA8nh-+vN(D-xMm0$&5sH%Pl>k_1cZX7Z&YOcD1bW)-M6ZWq(aktgIFwPo<nro"
    "00)^RwlEVsM=^K2ufsFvG4kp9vy#~mq84|fNEsoH5s6wD6rs|&F90X8v6-05bv8c&8!0J$=@T*%HQR3J4nKhlOQ`DrXdcd)2!Y~s"
    "hSNB8Z7?To)Pux8Ly0!Uwb05be8M7>h=oJlO)%&-?-^T|^AS4rhC!@sLp;Ba7ABF2d&LZIJ!wy4Yyil1@yz$Mv!uvUVoH`!ql}oz"
    "5tr7}%(p`O#$TEdN>ITeU(!8-$c)h`C6Jho5du)2=Lyj}ILk*?tYMh)dP)KvA@f>9irX=%hzRpYPz=;gh))uco}T0<B}}o0sv(h>"
    "2Y57racHaq)|Y9Y?TbVh5!q%ozTg^K`(z#vl@*e^)HJIN_{&?QoJyQ#r|h4PIlkWpQ%6Wcq=r^vH3ESzsG%Uplv2#hh)6+FkfZ}4"
    "1PFpK7-&U(5n%IT8Xvs)G*~Y}%IZevDH|w#+YjMb(#x5<DLHmLfQ@)0^Q@=TKH<Wm+F)v(R2{Xf1qOb@4ulu5%L=S6kt#l!P|Zl)"
    "m9nx=l6RBTIS{mys>XWy!({1ftX|ZicWp4oBP5us;0s;>t$8hjqQ(NEE}#~1>ULy-z7aEl8LD_t^#EMVW3ZR1y_As%F(HMmsoriO"
    "bdGOfm1?<F1QrMBd&ySx@w!ORZ-Gi=vMs~$239xX<VU8oVgXq=#5BKGz^<A`on>+cenP+Ywz#p9<TQ3SacSh1cb&W$^jBTnALIW}"
    "OCk8F_7**-WuWLtF~EG!;a%Sku-V|{PQ}WMaB+-%xUEYWNfk71lh5uzur|$ov0z~Sh{Vs!3<+RKK|xfRZJ!+_Dr1(VBA7EI^AVog"
    "GJIA_O~tMsX{1QBZVbUhzDb~XI{*N{g3t7`P$~PD8F4MRAzFS8io(~})=39^@+;(oli293^IQu(CK;r4Fa!Fz2Pv4-M<J{c>PCd+"
    "ePUQ-;mmb)9Nf*H0-9l)csPPz#|703<uyB_xdm-!LJ}q1u7_gLYu6B8d1_>Q3t4c`C=X2q0yD8%s>i(83Uu5=F%5fVm`Mx96EhOK"
    "r)jzw{Rbc0vB6d~gvQ^5(?0s9*hc=y5~NO*t{!VXcA=LbMa@hcewcQkx6Z%q=sV%UX?MGUGqLc@2WR8-V*FQUiHyCI){O-`%-nBl"
    "T$mJf#Kon52$8>i&9eoQ#CBs#&ot=g(90%i;)K+a)?2`Iry%ccdSAUgf~cys6JPtw?f<qE^`>LAOAP"
)

FLAC = base64.b85decode(
    "|M+>B00fthM*q%#(!b^Z_YQNT!0&+f{N@1E6jx^&qdb_`^b*#)B^44$ipb5x{hd|NbQ=0WiP+aEC6zakO`CV;rdF&Ny9kkqqIsWN"
    "^-?KyEiqKUN;(nkE|X0us>z~xP?mz_bI;v|JQ;S!C22R6jV%APl}oBAOlD%hh{N0Kxd!PnIW+R;SjwUCAe@p=P);O1{=fg4L)!Lj"
    "%*0d(c;>q$nI8+s-RJTH@%d#!zuy0gDpDnQJ;qaEUA%4iGSd-9wOp~t8^u=R!@RP&@aS1jE-OsTR6#K}I~ux>w^-nEqGc!w46sTj"
    "!_lRc`-R(V&+At&CK~Y~va9AY{<&#Lv%>Ef?n&k%0a)u~-cTtDiS3pw(PVFO^qA!Og-1<Sg_464q05=EQ4yH8Sxvq6X_BJLt#?o2"
    "A-Gs$O8WLo+Udl~aDCQH>5j@Ff0Y|@4Hix20{ZGTQdyNfIdsru5uErTy^-sYE|)}7456WtbqD3w#IFoRe4f_PbQ=6Zlz?He^-tPE"
    ">+(X;X%v)<kicQ2ruOR~>4`0dX*!9dVKwb4P(xdQXpHh>QPf#j?3h&cPDn&<ChX3xpP19y4KD|o2`p)-1vQPIpBY{-Qs^Q`CWt0~"
    "FO^7T|EbJn;!)6#p>(!uO;$}1N`;hHE8chRIo`*vIb%8WsA*;Wbf#-lN?|h@ghw8qT}U&@)k-Iq8pU-D$i)Pbg7SmY`UU^_Qi&^C"
    "I5Rt;QOh;iEad!9Kkq(}35Vu%>c0D?7EvQg^n0kH-oJR)^3}ycuWEVY5Wb5p2Zwk?Q*p?$o?K*^V4?iT+(I@XkT+W3AWu1yg(g@e"
    "GjXWe#z5gd%E1M4<>jMIM0QnN#dHal6pK73@2cRQWFQ$1dCnyQps0e`BJCDt@&~WZ52%!F)oNWRF**nwOUg*h#k`6yuk%dR65VsT"
    "eG!erGY`-2WS!(K=Tmd;l42G-=tcgNX38yHH<%0Q=-A2TRP^NYL0Cj{<c8Ws%0RkX5nSa9OcW?TC%<~^#8=6+ZBH?$#489!`rlOj"
    "t39|QE*B9?2;P^BG?d$2Vw^H0u)ru^HH;>mrYcG+unkd~%q#heD_xd~iDbltM(6#VR#WsEQ6NO@d6bf>m&mHIyYVTNqV-OKC1Plv"
    "Y4ZJ5)Vi9K#$F`|L|aScvs!B+Se{ZWp}B1D_hH8dJF!Vx&!t03zwKpnTAEUsn6M!?_WI62zDlZ3Jh9j_r*23ndnqU<JwBjO|IHYZ"
    "xuf$z6#|Y~q(qY=(LnpW-a>vpGpJSD*WqmvG^B&fWmfh3#ov=GDir%g%N&99S8x%X=9SIIBFYJQQdNSN^OJL-p#+7yM+21;nLtuk"
    "f>AXa4QyoYS8c2iS2bQtHPlCCN6csaI?|CZmELt+lg>l}vDZ1gpkfsh+NE2f=-TDu^ONe7{WaQ_$_@^PE@kCJXF|<oSJ&C6N{ep!"
    "T)v8j0b!5l*SEc{Tux^P+hop}bD<Z|sN0ZQwr@8VS5YvNOsFZ#=3=mj=756sNy<XHO%X^k1*R$&hzqZuJ24V-dtFn|X-0)B@xHgz"
    "Z~4#kzw<BmZgZbd{~-6g%YfAq*5jI{IG5LU7+1Y26_H8^Ne%>k+tpTe8U8|z=tG>2x|iUdow*2v#@UirVIqMnPcop8C%=}_)Ei7i"
    "1HlIJ$&}KPxRNE73_snnb@RaclKyyQETTDB%D#b=o^?@9TQ(Mir=H&2UhI>ulg@4T3@VtCipZrUWhV!e3qJRy6j!!(Y9XRo$0hk3"
    "&_E*|cb-UuVF|@Le|{(hUlS*OI>=9XUC3uZp>Zgq@_rbkWN}^4Ky#K+G98NPCFQD9ie60)PX^@DCrg}<6Hlc9VTKVj;9xSaki1)}"
    "nEJhw5^<JN8w!r28YD|f#Xi>c;dV(h5Q|40=JKIvSV?SwUTZ^3x9*OQX;X94Vp%FQJRP=_m6IC^_7h1jGELSNT=u(p5)OjW{|_$Y"
    "eQ#S&rw5#5?^k%C7JN;wFr{SHWGt(tYbBUcRF=(z;TgBL_i`TcHIlf3`!G;usZfNj{mbJqM>kcKy#`;>Cm|i|cTMt`^3asLU_mG("
    "a$qjjO?P#kc+7^s9HperE}3+fDlD$ZH%fCawdyIbcv34Vlavyi2>ZUOrR+2Mg&)Drf;#G6qI%~fA`=?+D;|W2#F2E%%!xhxwyL1M"
    "W+)yAG#1L{RF%Y$WUN#A?Te~E1Ac4zVUaVP%LY~y4rLQMdUENom?Sm&_U8AToivtnaky_%<eXMTDI_UBJD^+h^&o=5v!hW(5?&cE"
    "$mOB|Sns^{M0gMw)F=7l$gYt>cf+hy_O+abln9p=3BM@erbg~6x*weEl+H(@x><QLg~GR!Gm}xX`6H#yMyclVpsd3Pwr)2V*hpS9"
    "*IIjC$%z2VVFiUxQN;?C<wBorJ88Tmng~S0o)c+Muq-RJPNy}YrK9pAv)V-7wA>ZSO%Dc*rUit?qP(Q{w|QpE4DPqyJc$QEF@*!W"
    "xhGp@(`nJ?DLZBSXvLn>a?CJSHkk`7sTWBm6tyOkVQ@%o>HLaC!brAP5J_@|28vY(Os|L^nTmOk*3)(wen^0TX}R4$&*!&f<>K-Q"
    "2^j&1yIC}f>jd?g6@IBg*^FH?=_gW4S&VFyK`*ZEDX(}$Dk78=5*!M<x2dJ<Gwg*U;ns3HT5p1C=L9E4R?OBs2@nZld5@V2c{I9?"
    "q`qV*8i;q6O6GKw<gqNUQ~K>wzn(_?m;1#jWjvM)t^cx<%<3u4W}@Jj*W=j*_Q^tdH0Jwo!l}V9tfo>{RDO3r)9-3w4TEN8f(kUe"
    "a$FKk1R|l|c#=XR2#jhI(fObh(Wg$_ca)mew~+3EO7g)!<@_;89z|C}gPgK?$naNLFD+8IRPtDGdN+R~be+iYEZ$NTo8S{pM&m0B"
    "r)zZ9p4Y2jPBGX)VPDW=Mx}93!_v;0ZwV!$0chWZ+EgVA2`$sA&01-8KtgtV^*22i1(K4}vD;aJVKH#8VJ+?6S$e{|jrWfyqoBCE"
    "`@6YcTh_CA$>*6f)!b->ofGTMFj+R0i)!gtNhTGQ1+#H*NNvsi+=qmXY|0?M&KH^~Mj<PZ5I!>)a&=iv)MecwauKH2aMIr"
)
