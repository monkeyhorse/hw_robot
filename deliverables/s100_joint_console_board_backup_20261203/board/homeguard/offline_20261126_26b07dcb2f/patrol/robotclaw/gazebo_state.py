"""Gazebo-only ROS entity-state adapter; no ROS imports outside this boundary."""
import atexit,math,threading,uuid
_client=None
_lock=threading.RLock()

class GazeboStateClient:
    def __init__(self):
        import rclpy
        from rclpy.context import Context
        from rclpy.executors import SingleThreadedExecutor
        from gazebo_msgs.srv import GetEntityState,SetEntityState
        self.context=Context();rclpy.init(context=self.context)
        self.node=rclpy.create_node('home_fixture_'+uuid.uuid4().hex[:8],context=self.context)
        self.executor=SingleThreadedExecutor(context=self.context);self.executor.add_node(self.node)
        self.types=(GetEntityState,SetEntityState)
        self.get=self.node.create_client(GetEntityState,'/gazebo/get_entity_state')
        self.set=self.node.create_client(SetEntityState,'/gazebo/set_entity_state')
        atexit.register(self.close)

    def close(self):
        if self.context.ok():
            self.executor.shutdown();self.node.destroy_node();self.context.shutdown()

    def call(self,client,request):
        if not client.wait_for_service(timeout_sec=4):raise TimeoutError('Gazebo entity-state service unavailable')
        future=client.call_async(request);self.executor.spin_until_future_complete(future,timeout_sec=4)
        if not future.done():
            client.remove_pending_request(future);raise TimeoutError('Gazebo entity-state response timeout')
        response=future.result()
        if response is None or not response.success:raise RuntimeError('Gazebo entity state rejected')
        return response

    def read(self,name):
        request=self.types[0].Request();request.name=name;request.reference_frame='world'
        pose=self.call(self.get,request).state.pose;q=pose.orientation
        roll=math.atan2(2*(q.w*q.x+q.y*q.z),1-2*(q.x*q.x+q.y*q.y))
        pitch=math.asin(max(-1.,min(1.,2*(q.w*q.y-q.z*q.x))))
        yaw=math.atan2(2*(q.w*q.z+q.x*q.y),1-2*(q.y*q.y+q.z*q.z))
        return [pose.position.x,pose.position.y,pose.position.z,roll,pitch,yaw]

    def write(self,name,pose):
        if len(pose)!=6 or not all(math.isfinite(v) for v in pose):raise ValueError('Invalid fixture pose')
        request=self.types[1].Request();state=request.state;state.name=name;state.reference_frame='world'
        state.pose.position.x,state.pose.position.y,state.pose.position.z=map(float,pose[:3])
        roll,pitch,yaw=pose[3:];cr,sr=math.cos(roll/2),math.sin(roll/2);cp,sp=math.cos(pitch/2),math.sin(pitch/2);cy,sy=math.cos(yaw/2),math.sin(yaw/2)
        q=state.pose.orientation;q.x=sr*cp*cy-cr*sp*sy;q.y=cr*sp*cy+sr*cp*sy;q.z=cr*cp*sy-sr*sp*cy;q.w=cr*cp*cy+sr*sp*sy
        self.call(self.set,request)

def client():
    global _client
    if _client is None:_client=GazeboStateClient()
    return _client

def get_pose(name):
    with _lock:return client().read(name)

def set_pose(name,pose):
    with _lock:return client().write(name,pose)
