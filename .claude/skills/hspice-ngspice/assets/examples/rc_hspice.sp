* RC low-pass, HSPICE style (param sweep, temp list, .alter, tran+ac measures)
.option post=2 probe measdgt=5
.param rval=1k cval=1p vdd=1.0

v1   in  0   pulse(0 'vdd' 1n 10p 10p 5n 10n) ac 1
r1   in  out rval tc1=1e-3
c1   out 0   cval
rload out 0  100k

.temp 25 85
.tran 1p 12n sweep rval poi 2 1k 2k
.ac   dec 20 1meg 10g

.meas tran tdel  trig v(in)  val='vdd/2' rise=1 targ v(out) val='vdd/2' rise=1
.meas tran trise trig v(out) val='0.1*vdd' rise=1 targ v(out) val='0.9*vdd' rise=1
.meas tran ipk   max  i(r1)
.meas tran ratio param='trise/tdel'
.meas ac   f3db  when vdb(out)=-3
.meas ac   ph45  find vp(out) at=159meg
.meas ac   gain1m find v(out) at=1meg

.probe tran v(out)
.alter cval doubled
.param cval=2p
.end
