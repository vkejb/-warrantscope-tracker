"""All money endpoints are per closed trade. Resampling unit is session."""
import itertools
import math
import random
from collections import defaultdict
from statistics import mean, stdev


def metrics(values):
    wins=[v for v in values if v>0]
    losses=[v for v in values if v<0]
    equity=peak=drawdown=streak=longest=0
    for v in values:
        equity+=v
        peak=max(peak,equity)
        drawdown=max(drawdown,peak-equity)
        streak=streak+1 if v<0 else 0
        longest=max(longest,streak)
    ranked=sorted(values)
    def trimmed(n):
        return mean(ranked[:-n]) if len(ranked)>n else None
    return dict(n=len(values),ev=mean(values),total=sum(values),profit_factor=-sum(wins)/sum(losses) if losses else None,
                win_rate=len(wins)/len(values),mean_win=mean(wins) if wins else None,
                mean_loss=mean(losses) if losses else None,max_drawdown=drawdown,longest_loss_streak=longest,
                without_best_1_ev=trimmed(1),without_best_3_ev=trimmed(3),
                without_best_third_ev=trimmed(math.ceil(len(values)/3)))


def paired_interval(pairs):
    by_day=defaultdict(list)
    for day,v in pairs:
        by_day[day].append(v)
    days=[(sum(v),len(v)) for _,v in sorted(by_day.items())]
    if len(days)<2:
        return None
    rng=random.Random(101)
    values=[]
    for _ in range(2000):
        sample=rng.choices(days,k=len(days))
        values.append(sum(x for x,_ in sample)/sum(n for _,n in sample))
    values.sort()
    return [values[49],values[1949]]


def adjusted(session_sums):
    """Joint sign flips on centered-under-null (zero) session score sums. One-sided superiority."""
    names=sorted(session_sums)
    n=len(session_sums[names[0]])
    if not 2<=n<=16 or any(len(session_sums[k])!=n for k in names):
        raise ValueError('exact test requires aligned sessions')
    def score(values):
        norm=math.sqrt(sum(v*v for v in values))
        return sum(values)/norm if norm else 0
    observed={k:score(session_sums[k]) for k in names}
    order=sorted(names,key=lambda k:-observed[k])
    raw=dict.fromkeys(names,0)
    step=dict.fromkeys(names,0)
    for signs in itertools.product((-1,1),repeat=n):
        maximum=-math.inf
        for k in reversed(order):
            test=score([a*b for a,b in zip(signs,session_sums[k])])
            maximum=max(maximum,test)
            raw[k]+=test>=observed[k]-1e-12
            step[k]+=maximum>=observed[k]-1e-12
    denom=2**n
    running=0
    for k in order:
        running=max(running,step[k]/denom)
        step[k]=running
    p={k:v/denom for k,v in raw.items()}
    q={}
    running=1
    for rank,k in reversed(list(enumerate(sorted(names,key=p.get),1))):
        running=min(running,p[k]*len(names)/rank)
        q[k]=running
    return {k:dict(p=p[k],romano_wolf_panel_p=step[k],bh_panel_q=q[k]) for k in names}
