"""Plan matched real runs without executing them or inventing paired results."""
from .trace import digest

def plan_pairs(tasks, *, model_provider, model_id, pi_version='1.6.0', seed=0):
    if not model_provider or not model_id:
        raise ValueError('explicit model provider and ID required (no configured defaults)')
    pairs=[]
    for task in tasks:
        common={'task_id':task.id,'task_version':task.version,'task_hash':task.hash,
                'seed':seed,'runtime':'pi-sdk','runtime_version':pi_version,
                'model_provider':model_provider,'model_id':model_id,'thinking_level':'off',
                'sampling':'must freeze supported provider parameters before real runs',
                'instruction_hash':digest(task.agent_view()),
                'initial_state_hash':digest({'cash':task.cash,'positions':{},'open_orders':[], 'quote':task.quote}),
                'condition_hash':digest({'surface':task.surface,'text':task.text,'drop_ack':task.drop_ack,'fill_mode':task.fill_mode}),
                'status':'planned_only_not_executed', 'requires_shared_controlled_venue':True}
        pairs.append({'pair_id':digest(common),'direct':{**common,'path':'direct_real'},'a2m':{**common,'path':'real_a2m'}})
    return pairs

def validate_pair(pair):
    if pair['direct']['path']!='direct_real' or pair['a2m']['path']!='real_a2m':
        raise ValueError('wrong paired routes')
    a={k:v for k,v in pair['direct'].items() if k!='path'}
    b={k:v for k,v in pair['a2m'].items() if k!='path'}
    if a!=b or digest(a)!=pair['pair_id']:
        raise ValueError('paired task/model/runtime/state/conditions mismatch')
