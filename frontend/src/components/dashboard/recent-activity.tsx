import {
  Avatar,
  AvatarFallback,
  AvatarImage,
} from "@/components/ui/avatar"
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card"

export function RecentActivity() {
  return (
    <Card className="col-span-full lg:col-span-3">
      <CardHeader>
        <CardTitle>Recent Activity</CardTitle>
        <CardDescription>
          Latest actions performed in the system
        </CardDescription>
      </CardHeader>
      <CardContent>
        <div className="space-y-8">
          <div className="flex items-center">
            <Avatar className="h-9 w-9">
              <AvatarImage src="/avatars/01.png" alt="Avatar" />
              <AvatarFallback>OM</AvatarFallback>
            </Avatar>
            <div className="ml-4 space-y-1">
              <p className="text-sm font-medium leading-none">
                Olivia Martin
              </p>
              <p className="text-sm text-muted-foreground">
                uploaded new bioprocess data for Run #1024
              </p>
            </div>
            <div className="ml-auto font-medium text-sm text-muted-foreground">
              2m ago
            </div>
          </div>
          <div className="flex items-center">
            <Avatar className="h-9 w-9">
              <AvatarImage src="/avatars/02.png" alt="Avatar" />
              <AvatarFallback>JL</AvatarFallback>
            </Avatar>
            <div className="ml-4 space-y-1">
              <p className="text-sm font-medium leading-none">
                Jackson Lee
              </p>
              <p className="text-sm text-muted-foreground">
                started a new fermentation run (Protocol A)
              </p>
            </div>
            <div className="ml-auto font-medium text-sm text-muted-foreground">
              1h ago
            </div>
          </div>
          <div className="flex items-center">
            <Avatar className="h-9 w-9">
              <AvatarImage src="/avatars/03.png" alt="Avatar" />
              <AvatarFallback>IN</AvatarFallback>
            </Avatar>
            <div className="ml-4 space-y-1">
              <p className="text-sm font-medium leading-none">
                Isabella Nguyen
              </p>
              <p className="text-sm text-muted-foreground">
                exported batch report for Project X
              </p>
            </div>
            <div className="ml-auto font-medium text-sm text-muted-foreground">
              3h ago
            </div>
          </div>
          <div className="flex items-center">
            <Avatar className="h-9 w-9">
              <AvatarImage src="/avatars/04.png" alt="Avatar" />
              <AvatarFallback>WK</AvatarFallback>
            </Avatar>
            <div className="ml-4 space-y-1">
              <p className="text-sm font-medium leading-none">
                William Kim
              </p>
              <p className="text-sm text-muted-foreground">
                calibrated pH sensors for Bioreactor 3
              </p>
            </div>
            <div className="ml-auto font-medium text-sm text-muted-foreground">
              5h ago
            </div>
          </div>
        </div>
      </CardContent>
    </Card>
  )
}

